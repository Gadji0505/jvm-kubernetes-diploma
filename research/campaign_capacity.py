"""Project sealed campaign traffic and retention from audited CPU archives."""
from __future__ import annotations

import argparse
import hashlib
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from analysis.study_bundle import document
from analysis.study_telemetry import measurement_event
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import MAX_PLAN_BYTES, parse_plan
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.domain import integer
from jvm_optimizer.journal import canonical

GIB = 1024**3
MIB = 1024**2
DEFAULT_EXPORT_BYTES = 4 * GIB
DEFAULT_EXPORT_FILES = 10000
HOST_RESERVE = 6 * GIB
GUEST_RESERVE = 256 * MIB
CAMPAIGN_AUDIT_METADATA = 32 * MIB
SUMMARY = ROOT / 'outputs/cpu-followup-final/summary.json'
EVIDENCE = ROOT / 'docs/evidence'
SOURCES = {
    'original': 'phase-7-cpu-followup',
    'continuation': 'phase-7-cpu-followup',
    'utc_projection': 'phase-7-cpu-followup-utc-suffix',
    'restart_before_19': 'phase-7-cpu-followup-final',
    'restart_before_20': 'phase-7-cpu-followup-slot20',
}


@dataclass(frozen=True, slots=True)
class StorageSample:
    ordinal: int
    arrivals: int
    request_bytes: int
    auxiliary_bytes: int
    archive_bytes: int
    files: int
    audit_sha256: str


def observed_storage(summary: Path = SUMMARY) -> list[StorageSample]:
    results = document(summary.read_bytes())
    samples: list[StorageSample] = []
    for row in results['rows']:
        if 'audit_sha256' not in row:
            continue
        base = EVIDENCE / SOURCES[row['environment']] / f"{row['ordinal']:02}"
        audit_path, archive_proof = base / 'audit.json', base / 'archive/roundtrip.json'
        audit = document(audit_path.read_bytes())
        archived = document(archive_proof.read_bytes())
        require(row['audit_sha256'] == sha(audit_path)
                and audit['archival_proof_sha256'] == sha(archive_proof)
                and audit['archival_data_sha256'] == archived['archive_sha256'] == sha(base / 'archive/session.tar.gz'),
                'Calibration archive is not bound to the recorded audit')
        files = archived['source_files']
        requests = sum(file['bytes'] for file in files if file['path'].startswith('requests/'))
        operations = base / 'session/operations.jsonl'
        operation, = [file for file in files if file['path'] == 'operations.jsonl']
        require(sha(operations) == operation['sha256'], 'Calibration operations hash differs')
        warmup = measurement_event(operations)['warmup']
        arrivals = audit['window']['metrics']['scheduled'] + (warmup['scheduled'] if warmup is not None else 0)
        raw = sum(file['bytes'] for file in files)
        require(archived['raw_bytes'] == raw and raw >= requests > 0 and arrivals > 0,
                'Malformed calibration archive byte totals')
        samples.append(StorageSample(row['ordinal'], arrivals, requests, raw - requests, archived['archive_bytes'],
                                     len(files), row['audit_sha256']))
    require(bool(samples), 'Expected audited storage samples')
    return samples


def margin(value: int) -> int:
    return (5 * value + 3) // 4


def retention(raw: list[int], archives: list[int]) -> dict[str, int]:
    """Capacity by copy placement. Archive-retention is a forecast, without deletion."""
    require(len(raw) == len(archives) and bool(raw), 'Campaign byte forecasts required')
    expanded, compressed = sum(raw), sum(archives)
    audit = len(raw) * CAMPAIGN_AUDIT_METADATA
    # Retained: PV source, host export, independent restored copy, raw Git objects,
    # plus exported stream archive, local archival copy and compressed Git objects.
    expanded_host = margin(4 * expanded + 3 * compressed + audit) + HOST_RESERVE
    # One active PV session, export and restored copies coexist until verification.
    # The persistent compressed copies account for local, spool and Git storage.
    archive_peak = 0
    accumulated = 0
    for session_raw, archived in zip(raw, archives, strict=True):
        accumulated += archived
        archive_peak = max(archive_peak, 3 * session_raw + 3 * accumulated)
    archive_host = margin(archive_peak + audit) + HOST_RESERVE
    return dict(retained_host_bytes=expanded_host, retained_guest_bytes=margin(expanded) + GUEST_RESERVE,
                archive_only_host_bytes=archive_host, archive_only_guest_bytes=margin(max(raw)) + GUEST_RESERVE)


def requirements(plan: Path, expected_sha: str, samples: list[StorageSample], live: dict[str, Any], *,
                 export_max_bytes: int = DEFAULT_EXPORT_BYTES) -> dict[str, Any]:
    integer('streaming byte ceiling', export_max_bytes)
    with plan.open('rb') as source:
        content = source.read(MAX_PLAN_BYTES + 1)
    require(len(content) <= MAX_PLAN_BYTES and hashlib.sha256(content).hexdigest() == expected_sha,
            'Plan bytes differ from the expected hash')
    parsed = document(content)
    per_arrival = max(300, *(math.ceil(sample.request_bytes / sample.arrivals) for sample in samples))
    per_trial_aux = max(sample.auxiliary_bytes for sample in samples)
    archive_fraction = max(sample.archive_bytes / (sample.request_bytes + sample.auxiliary_bytes) for sample in samples)
    sample_files = max(sample.files for sample in samples)
    rows: list[dict[str, Any]] = []
    for arm in parsed['arms']:
        session = arm['session']
        bound = parse_plan(content, expected_sha, session)
        config = load_configuration(plan.with_name(session + '.json'))
        bound.validate_config(config)
        traffic = execution_configuration(config).traffic
        arrivals = 0
        traffic_seconds = 0.0
        for scale in bound.scales:
            stages = traffic.scaled(scale)
            arrivals += math.ceil(traffic.warmup_s * stages[0].start_rps)
            arrivals += math.ceil(sum(stage.expected_arrivals for stage in stages))
            traffic_seconds += traffic.warmup_s + sum(stage.duration_s for stage in stages)
        raw = arrivals * per_arrival + len(bound.scales) * per_trial_aux
        archive = math.ceil(raw * archive_fraction)
        files = sample_files * len(bound.scales)
        rows.append(dict(session=session, block=bound.arm.block, method=bound.arm.method, attempts=len(bound.scales),
                         arrival_process=traffic.runner.arrival_process, arrivals=arrivals,
                         traffic_seconds=traffic_seconds, raw_bytes=raw, archive_bytes=archive, files=files,
                         exporter_default_fits=margin(raw) <= DEFAULT_EXPORT_BYTES and files <= DEFAULT_EXPORT_FILES,
                         exporter_configured_fits=margin(raw) <= export_max_bytes and files <= DEFAULT_EXPORT_FILES))
    retained = retention([row['raw_bytes'] for row in rows], [row['archive_bytes'] for row in rows])
    workspace, docker, guest = (live[name] for name in ('workspace_free_bytes', 'docker_storage_free_bytes',
                                                       'guest_pv_free_bytes'))
    for free in (workspace, docker, guest):
        integer('reported filesystem availability', free, 0)
    host = min(workspace, docker)
    configured = all(row['exporter_configured_fits'] for row in rows)
    return dict(schema=1, status='CAPACITY_PROJECTION_ONLY', plan_sha256=expected_sha,
                calibration_summary_sha256=sha(SUMMARY),
                assumptions=dict(request_bytes_per_arrival=per_arrival, auxiliary_bytes_per_trial=per_trial_aux,
                                 observed_archive_fraction=archive_fraction, margin_percent=25,
                                 host_reserve_bytes=HOST_RESERVE, guest_reserve_bytes=GUEST_RESERVE,
                                 host_metadata_bytes_per_campaign=CAMPAIGN_AUDIT_METADATA,
                                 exporter_limit_bytes=export_max_bytes, exporter_limit_files=DEFAULT_EXPORT_FILES),
                scope=('Estimated storage from archived CPU traffic. The archive-only forecast assumes '
                       'verified retirement of expanded copies and reuse or reclamation of guest allocation. '
                       'Arrival counts for stochastic schedules and compression are estimates. '
                       'The report does not admit a campaign or benchmark export throughput.'),
                observed_samples=[asdict(sample) for sample in samples],
                disk_snapshot=dict(at=live['at'], workspace_free_bytes=workspace, docker_free_bytes=docker,
                                   guest_pv_free_bytes=guest, pvc_uid=live['pvc_uid'], pv_uid=live['pv_uid']),
                campaigns=len(rows), attempts=sum(row['attempts'] for row in rows),
                traffic_seconds=sum(row['traffic_seconds'] for row in rows), rows=rows, retention=retained,
                retained_fits=configured and host >= retained['retained_host_bytes'] and guest >= retained['retained_guest_bytes'],
                archive_only_forecast_fits=configured and host >= retained['archive_only_host_bytes']
                and guest >= retained['archive_only_guest_bytes'])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('sha256')
    parser.add_argument('snapshot', type=Path, help='Live host and PVC availability receipt')
    parser.add_argument('output', type=Path)
    parser.add_argument('--export-max-bytes', type=int, default=DEFAULT_EXPORT_BYTES)
    args = parser.parse_args()
    report = requirements(args.plan, args.sha256, observed_storage(), document(args.snapshot.read_bytes()),
                          export_max_bytes=args.export_max_bytes)
    with args.output.open('xb') as output:
        output.write(canonical(report) + b'\n')
    print(f"{report['campaigns']} campaigns, {report['attempts']} attempts, "
          f"retained_fits={report['retained_fits']}, archive_forecast_fits={report['archive_only_forecast_fits']}")


if __name__ == '__main__':
    main()
