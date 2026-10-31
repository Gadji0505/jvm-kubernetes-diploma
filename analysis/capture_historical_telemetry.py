"""Archive supplementary historical Prometheus answers for all reference runs.

Read-only API requests, exclusive output directory, bounded subprocess timeouts.
This extraction is post-hoc and does not alter the frozen measurement dataset.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

from analysis.warmup_statistics import ROOT, require, sha

METRICS = ('jvm_compilation_time_ms_total', 'jvm_gc_pause_seconds_count',
           'jvm_gc_pause_seconds_sum', 'process_start_time_seconds', 'jvm_threads_live_threads')


def selector(metric: str, pods: list[str], jvms: list[str]) -> str:
    require(bool(pods) and len(pods) == len(jvms) == 2, 'Expected two attributed JVMs')
    return (metric + '{namespace="jvm-opt",job="target",pod=~' + json.dumps('|'.join(pods))
            + ',jvm_run_id=~' + json.dumps('|'.join(jvms)) + '}')


def capture() -> None:
    output = ROOT / 'docs/evidence/phase-7-historical-telemetry'
    require(not output.exists(), 'Archive exists: preserve it; no implicit overwrite/retry')
    output.mkdir()
    statistics_path = ROOT / 'outputs/warmup-analysis/statistics.json'
    statistics = json.loads(statistics_path.read_bytes())
    receipt: dict[str, Any] = dict(status='CAPTURING', started_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        scope='Supplementary post-hoc historical queries; not part of original frozen observation reports.',
        source_sha256=sha(Path(__file__)), references=[])
    manifest = output / 'receipt.json'
    manifest.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    for run in statistics['runs']:
        if run['warmup_s'] != 160:
            continue
        directory = ROOT / 'docs/evidence/phase-7-warmup-v2' / f"{run['ordinal']:02}"
        audit_path, operations_path = directory / 'audit.json', directory / 'session/operations.jsonl'
        for path in (audit_path, operations_path):
            require(sha(path) == statistics['sources_sha256'][path.relative_to(ROOT).as_posix()], 'Changed original source')
        events = [json.loads(line)['event'] for line in operations_path.read_bytes().splitlines()]
        event, = [e for e in events if e['kind'] == 'controller_measurement']
        audit = json.loads(audit_path.read_bytes())
        pods = [p['name'] for p in event['report']['scope']['pods']]
        jvms = [c[2] for c in audit['window']['cohort']]
        start, end = event['warmup']['started_at'], event['load']['offered_end_at']
        item: dict[str, Any] = dict(ordinal=run['ordinal'], block=run['block'], workload=run['workload'],
            audit_sha256=sha(audit_path), operations_sha256=sha(operations_path), start=start, end=end,
            measure_start=event['load']['started_at'], step=5, pods=pods, jvm_run_ids=jvms, queries=[])
        receipt['references'].append(item)
        destination = output / f"{run['ordinal']:02}"
        destination.mkdir()
        all_selector = selector('', pods, jvms).replace('{', '{__name__=~' + json.dumps('|'.join(METRICS)) + ',', 1)
        queries = [('values', all_selector)] + [(name + '-age', 'time() - timestamp(' + selector(name, pods, jvms) + ')') for name in METRICS]
        for name, query in queries:
            params = urllib.parse.urlencode(dict(query=query, start=start, end=end, step=5))
            url = '/api/v1/namespaces/monitoring/services/jvm-monitoring-prometheus:9090/proxy/api/v1/query_range?' + params
            args = ['kubectl', '--kubeconfig', str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'),
                    '--context', 'kind-jvm-opt', '--request-timeout=20s', 'get', '--raw', url]
            completed = subprocess.run(args, capture_output=True, timeout=30, check=False)
            path = destination / (name + '.json')
            path.write_bytes(completed.stdout)
            query_receipt: dict[str, Any] = dict(name=name, query=query, observed_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                exit_code=completed.returncode, stderr=completed.stderr.decode('utf-8'),
                file=path.relative_to(output).as_posix(), sha256=sha(path))
            item['queries'].append(query_receipt)
            manifest.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            require(completed.returncode == 0, 'Historical API request failed; partial evidence preserved')
            data = json.loads(completed.stdout)
            require(data['status'] == 'success' and data['data']['resultType'] == 'matrix', 'Unexpected Prometheus response')
            query_receipt.update(series=len(data['data']['result']),
                                 samples=sum(len(s['values']) for s in data['data']['result']),
                                 warnings=data.get('warnings', []), infos=data.get('infos', []))
            manifest.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('ARCHIVED', run['ordinal'], run['workload'], [(q['name'], q['series'], q['samples']) for q in item['queries']], flush=True)
    require(len(receipt['references']) == 10, 'Incomplete reference set')
    receipt.update(status='CAPTURED_NOT_YET_AUDITED', completed_at=dt.datetime.now(dt.timezone.utc).isoformat())
    manifest.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    capture()
