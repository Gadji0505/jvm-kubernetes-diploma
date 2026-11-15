"""Sealed bounded study execution; same-UID resume, no uncertain create retries.

The completed 30-run executor is unchanged. Only its generic object/observation
functions are reused; a new audit completes telemetry/archive gates before WAL
slot_audited. One invocation handles one slot or observes its existing Job.
"""
from __future__ import annotations

import argparse
import math
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from analysis.prepare_cpu_followup import IMAGE
from analysis.study_bundle import StudySlot, contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger, text
from analysis.study_files import exact_file
from analysis.study_initialize import initialize_pair
from analysis.study_initialization import verify_initialization
from analysis.study_storage import archive_session, capacity, verify_archive
from analysis.study_telemetry import capture_slot, measurement_event
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import load_configuration
from jvm_optimizer.journal import Journal, canonical, mapping
from jvm_optimizer.runtime import EngineRuntime
from scripts.execute_warmup import get, objects, observe
from scripts.export_optimizer_session import kubectl
from scripts.verify_calibration_window import verify as verify_window
from scripts.warmup_initialization import check_lag, run_helper
from scripts.warmup_job_control import reconcile, verify_config_map

RUNTIME = ROOT / 'docs/evidence/phase-7-direct-runner-image-check.json'
PROVENANCE = ROOT / 'docs/evidence/phase-7-direct-runner-import.json'
INITIAL = ROOT / 'infra/optimizer/pilot-allocation-1.json'
PREREQUISITE = ROOT / 'docs/evidence/phase-7-study-storage-roundtrip.json'
FROZEN = 'FROZEN_BEFORE_ANY_CPU_FOLLOWUP_JOB'


def job_name(prepared: StudySlot) -> str:
    return text(mapping(prepared.job['metadata'],'Job metadata')['name'])


def config_map_name(prepared: StudySlot) -> str:
    return text(mapping(prepared.config_map['metadata'],'ConfigMap metadata')['name'])


def recipe(bundle: Path) -> dict[str, Any]:
    """Local candidate recipe; actual seal publication also checks live isolation."""
    slots = load_slots(bundle)
    runtime = asdict(EngineRuntime.discover())
    runner = document(RUNTIME.read_bytes())['runtime']
    require(runtime['source_sha256'] == runner['source_sha256']
            and runtime['numpy'] == '2.3.5' and runtime['blas_num_threads'] == '1', 'Pinned host/runner runtime differs')
    code = sorted({*ROOT.joinpath('analysis').rglob('*.py'), *ROOT.joinpath('scripts').rglob('*.py'),
        *ROOT.joinpath('src/optimizer-engine').rglob('*.py'), *ROOT.joinpath('src/load-generator').rglob('*.py')})
    inputs = [ROOT/'docs/cpu-followup-protocol.md', INITIAL, RUNTIME, PROVENANCE,
        ROOT/'docs/evidence/phase-6-oom-target-import.json', PREREQUISITE,
        ROOT/'docs/evidence/phase-7-study-storage-roundtrip.tar.gz', ROOT/'pyright-cpu-followup.json',
        ROOT/'docs/evidence/phase-7-cpu-ergonomics-current.json', ROOT/'docs/evidence/phase-7-cpu-followup-quota.json']
    return dict(schema=1, study=asdict(contract(slots)), archive_sha256=sha(bundle),
        files_sha256={p.relative_to(ROOT).as_posix():sha(p) for p in [*code,*inputs]},
        host_runtime=runtime, runner_runtime=runner)


def validate_seal(bundle: Path, path: Path) -> dict[str, str]:
    sealed = document(path.read_bytes())
    require(type(sealed['schema']) is int and sealed['schema'] == 1 and sealed['status'] == FROZEN, 'Actual pre-data study seal required')
    require(sealed['runner_image']==IMAGE and set(sealed['node_images'])=={'jvm-opt-control-plane','jvm-opt-worker','jvm-opt-worker2'}
            and all(IMAGE in image['repo_digests'] for image in sealed['node_images'].values()), 'Sealed node image attestation differs')
    require(sealed['prerequisite_archive_sha256']==document(PREREQUISITE.read_bytes())['archive_sha256'], 'Sealed archive prerequisite differs')
    expected = recipe(bundle)
    recorded = sealed['recipe']
    require(set(recorded['files_sha256']) == set(expected['files_sha256']), 'Seal omits required dependencies')
    for relative, digest in expected['files_sha256'].items():
        require(recorded['files_sha256'][relative] == digest, 'Sealed dependency changed: ' + relative)
    require(canonical(recorded) == canonical(expected), 'Sealed source/runtime/study recipe differs')
    return dict(archive_sha256=sha(bundle), protocol_sha256=sha(ROOT/'docs/cpu-followup-protocol.md'),
        controller_sha256=sha(Path(__file__)), runtime_sha256=sha(RUNTIME), execution_seal_sha256=sha(path))


def archival_prerequisite() -> dict[str, Any]:
    proof = document(PREREQUISITE.read_bytes())
    root = ROOT/'artifacts/runtime/study-storage-prerequisite'
    root.mkdir(parents=True, exist_ok=True)
    exact_file(root/'roundtrip.json', PREREQUISITE.read_bytes())
    archive = ROOT/'docs/evidence/phase-7-study-storage-roundtrip.tar.gz'
    require(sha(archive) == proof['archive_sha256'], 'Prerequisite archive bytes changed')
    # This bounded prerequisite archive is3.3MB; actual per-run archives stream.
    exact_file(root/'session.tar.gz', archive.read_bytes())
    return verify_archive(ROOT/proof['source'], root, proof['session'])


def write_seal(bundle: Path, path: Path) -> None:
    require(path.resolve().is_relative_to(ROOT) and not path.exists(), 'New workspace execution seal required')
    slots = load_slots(bundle)
    jobs = document(kubectl('get','jobs','-o','json').encode())['items']
    planned = {job_name(s) for s in slots}
    require(not any(j['metadata']['name'] in planned for j in jobs), 'Study Job exists before pre-data seal')
    require(all(any(c['type'] in ('Complete','Failed') and c['status']=='True'
                    for c in j.get('status',{}).get('conditions',[])) for j in jobs), 'Active optimizer Job exists')
    for slot in slots:
        require(get('configmap',config_map_name(slot)) is None, 'Study ConfigMap exists before seal')
    images: dict[str, Any] = {}
    for node in ('jvm-opt-control-plane','jvm-opt-worker','jvm-opt-worker2'):
        result = subprocess.run(['docker','exec',node,'crictl','inspecti',IMAGE],capture_output=True,timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        require(result.returncode == 0, 'Pinned runner image unavailable on node')
        status = document(result.stdout)['status']
        require(IMAGE in status['repoDigests'], 'Actual runner digest differs')
        images[node] = dict(id=status['id'], repo_digests=status['repoDigests'])
    prerequisite = archival_prerequisite()
    sealed = dict(schema=1,status=FROZEN,at=datetime.now(timezone.utc).isoformat(), recipe=recipe(bundle),
        runner_image=IMAGE,node_images=images,previous_terminal_jobs=len(jobs),
        prerequisite_archive_sha256=prerequisite['archive_sha256'])
    exact_file(path,canonical(sealed)+b'\n')
    print('PASS pre-data seal; no study Job or rollout created',flush=True)


def verify_initialization_sources(directory: Path, prepared: StudySlot) -> dict[str, Any]:
    init = directory/'initialization'
    recorded = document((init/'initialization-proof.json').read_bytes())
    initial = load_configuration(init/'initial-config.json')
    # All policy kinds here expose canonical bytes, but this state must be direct.
    from jvm_optimizer.configuration import DirectRunConfiguration
    require(isinstance(initial,DirectRunConfiguration),'Direct initial policy required')
    if not isinstance(initial,DirectRunConfiguration):
        raise ValueError('Wrong initial policy kind')
    proof = verify_initialization(init/'operator-192-report.json',init/'operator-128-report.json',init/'after-128-report.json',
        init/'operator-192.jsonl',init/'operator-128.jsonl',initial=initial.execution.controller.baseline,
        desired=prepared.configuration.execution.controller.baseline,
        configuration_paths=(init/'operator-192-config.json',init/'operator-128-config.json'))
    require(all(recorded.get(k)==v for k,v in proof.items()),'Initialization source replay differs')
    require(recorded['study_binding_sha256']==sha(init/'binding.json')
            and recorded['initial_policy_sha256']==sha(init/'initial-config.json'),'Initialization additional binding differs')
    return recorded


def cached_primary(directory: Path, prepared: StudySlot, ledger: StudyExecutionLedger, *, ordinal: int | None=None) -> dict[str, Any]:
    proof = document((directory/'primary.json').read_bytes())
    if ordinal is not None:
        require(type(ordinal) is int and 1<=ordinal<=len(ledger.states),'Existing primary ordinal required')
    state = ledger.current if ordinal is None else ledger.states[ordinal-1]
    require(state is not None and proof['ordinal']==state.ordinal==prepared.ordinal
            and proof['job_uid']==state.job_uid and proof['session']==state.session
            and proof['archive_sha256']==prepared.archive_sha256 and proof['status']=='PASS','Primary binding differs')
    for relative,digest in proof['files_sha256'].items():
        path=(directory/relative).resolve()
        require(path.is_relative_to(directory.resolve()) and sha(path)==digest,'Primary source bytes changed')
    for file in document((directory/'session/export-manifest.json').read_bytes())['files']:
        path=(directory/'session'/file['path']).resolve()
        require(path.is_relative_to((directory/'session').resolve()) and sha(path)==file['sha256'],'Raw exported source bytes changed')
    verify_initialization_sources(directory,prepared)
    terminals=[e for e in ledger.journal.events if e['kind']=='job_terminal' and e['ordinal']==prepared.ordinal]
    require(len(terminals)==1 and mapping(terminals[0]['payload'],'terminal payload')['evidence_sha256']==sha(directory/'job-terminal.json'), 'Durable terminal SHA differs')
    return proof


def primary_audit(prepared: StudySlot, directory: Path, ledger: StudyExecutionLedger, *,
                  runtime_evidence: Path = RUNTIME, image_provenance: Path = PROVENANCE,
                  require_clock: bool = False) -> dict[str, Any]:
    state = ledger.current
    require(state is not None and state.phase=='job_terminal' and state.fault is None,'Unfaulted terminal slot required')
    if state is None:
        raise ValueError('Missing terminal state')
    live = get('job',job_name(prepared))
    observed = reconcile(prepared.job,live,recorded_uid=state.job_uid,create_intent=True,create_attempted=True)
    require(observed.action=='terminal' and observed.outcome==state.terminal_outcome,'Terminal Job changed')
    terminals=[e for e in ledger.journal.events if e['kind']=='job_terminal' and e['ordinal']==prepared.ordinal]
    require(len(terminals)==1 and mapping(terminals[0]['payload'],'terminal payload')['evidence_sha256']==sha(directory/'job-terminal.json'), 'Durable terminal SHA differs')
    saved_terminal=reconcile(prepared.job,document((directory/'job-terminal.json').read_bytes()),
        recorded_uid=state.job_uid,create_intent=True,create_attempted=True)
    require(saved_terminal.outcome==state.terminal_outcome,'Saved terminal outcome differs')
    if (directory/'primary.json').exists():
        return cached_primary(directory,prepared,ledger)
    pods = document(kubectl('get','pods','-l','job-name='+job_name(prepared),'-o','json').encode())
    require(len(pods['items'])==1,'Exactly one runner Pod required')
    pod = pods['items'][0]
    require(any(o.get('controller') is True and o.get('kind')=='Job' and o.get('uid')==state.job_uid
                for o in pod['metadata']['ownerReferences']),'Runner owner UID differs')
    require(len(pod['status']['containerStatuses'])==1,'Unexpected runner containers')
    status = pod['status']['containerStatuses'][0]
    require(status['restartCount']==0,'Runner restarted')
    if require_clock:
        image = document(image_provenance.read_bytes())
        require(status['imageID'] in image['nodes'][pod['spec']['nodeName']]['repo_digests'],
                'Actual runner image differs from continuation attestation')
    terminated = status['state']['terminated']
    exact_file(directory/'job-pods.json',canonical(pods)+b'\n')
    if not (directory/'job-logs.txt').exists():
        exact_file(directory/'job-logs.txt',kubectl('logs','job/'+job_name(prepared)).encode())
    export = directory/'session'
    if not export.exists():
        require(not (directory/'export.log').exists(),'Partial export needs explicit diagnosis')
        run_helper('export_optimizer_stream.py',['--session',state.session,'--output',str(export),'--provenance',str(image_provenance)],directory/'export.log')
    run_helper('verify_online_session.py',[str(export),'--attempts','1','--require-modes','baseline','--runtime-evidence',str(runtime_evidence)],
        directory/f'raw-audit-{time.time_ns()}.log')
    run_helper('verify_online_target_state.py',[str(export)],directory/f'actual-target-{time.time_ns()}.log')
    exported,verified,actual=(document((export/name).read_bytes()) for name in ('export-manifest.json','verification.json','actual-target.json'))
    require(exported['status']==verified['status']==actual['status']=='PASS'
            and exported['session']==verified['session']==state.session,'Primary export/verification failed')
    require(verified['attempts']==verified['observations']==1 and verified['failed_trials']==0,'Incomplete/invalid trial')
    require(actual['expected']==prepared.configuration.execution.controller.baseline.to_dict()
            and load_configuration(export/'configuration.json').canonical_bytes==prepared.configuration.canonical_bytes,'Frozen baseline/policy differs')
    for file in exported['files']:
        path=(export/file['path']).resolve()
        require(path.is_relative_to(export.resolve()) and sha(path)==file['sha256'],'Exported bytes changed')
    event=measurement_event(export/'operations.jsonl')
    require(not require_clock or 'traffic_clock' in event, 'Continuation clock evidence missing')
    with Journal(export/'operations.jsonl') as journal:
        events=journal.events
    starts=[e for e in events if e['kind']=='cli_session_started']
    require(len(starts)==1 and starts[0]['schedule']==[1.0],'Frozen physical schedule differs')
    require(len(verified['trials'])==1,'Exactly one trial required')
    window=document(canonical(verify_window(export,prepared.configuration,event,verified['trials'][0],1.0)))
    init=verify_initialization_sources(directory,prepared)
    initialization=init['initialization']
    ready=[e for e in ledger.journal.events if e['kind']=='initialization_ready' and e['ordinal']==state.ordinal]
    require(len(ready)==1 and mapping(ready[0]['payload'],'ready payload')['report_sha256']==sha(directory/'initialization/initialization-proof.json'), 'Durable initialization SHA differs')
    expected_cohort=initialization['cohort']
    final_cohort=sorted((p['uid'],p['container_id'],p['configuration']['jvmRunId']) for p in actual['pods'])
    require(canonical(window['cohort'])==canonical(expected_cohort)==canonical(final_cohort),'Measured/final/initialized cohorts differ')
    lag=check_lag(initialization['completed_at'],event['warmup']['started_at'])
    require(window['metrics']['oom_kills']==window['metrics']['restarts']==0,'Measurement safety violation')
    ends=[e for e in events if e['kind'] in ('cli_session_finished','cli_session_error')]
    accepted=window['outcome']['category']=='accepted'
    require(len(ends)==1 and terminated['exitCode']==(0 if accepted else 3)
            and ends[0]['kind']==('cli_session_finished' if accepted else 'cli_session_error')
            and state.terminal_outcome==('Complete' if accepted else 'Failed'),'Outcome/exit/terminal state differs')
    if not accepted:
        require(ends[0]['error_type']=='BaselineRejected','Non-SLO terminal failure')
    files=('job-terminal.json','job-pods.json','job-logs.txt','session/export-manifest.json',
           'session/verification.json','session/actual-target.json','initialization/initialization-proof.json')
    proof=dict(status='PASS',ordinal=prepared.ordinal,session=state.session,job_uid=state.job_uid,
        archive_sha256=prepared.archive_sha256,window=window,actual_initialization_lag_s=lag,
        files_sha256={name:sha(directory/name) for name in files},scope='Primary measurement only; telemetry/archive gates still required.')
    exact_file(directory/'primary.json',canonical(proof)+b'\n')
    return cached_primary(directory,prepared,ledger)


def finish_audit(prepared: StudySlot, directory: Path, ledger: StudyExecutionLedger, *,
                 runtime_evidence: Path = RUNTIME, image_provenance: Path = PROVENANCE,
                 require_clock: bool = False) -> dict[str, Any]:
    primary=primary_audit(prepared,directory,ledger,runtime_evidence=runtime_evidence,
                          image_provenance=image_provenance,require_clock=require_clock)
    telemetry=capture_slot(prepared,directory/'session',directory/'telemetry')
    archived=verify_archive(directory/'session',directory/'archive',prepared.run.session) if (directory/'archive').exists() else archive_session(
        directory/'session',directory/'archive',prepared.run.session)
    proof=dict(status='PASS',ordinal=prepared.ordinal,session=prepared.run.session,archive_sha256=prepared.archive_sha256,
        primary_sha256=sha(directory/'primary.json'),telemetry_sha256=sha(directory/'telemetry/audit.json'),
        archival_proof_sha256=sha(directory/'archive/roundtrip.json'),archival_data_sha256=archived['archive_sha256'],
        actual_initialization_lag_s=primary['actual_initialization_lag_s'],window=primary['window'],
        supplementary_measurement_s=telemetry['measurement_s'],
        scope='One fresh deployment run, primary + prospective telemetry + byte archival gates; not algorithm comparison.')
    exact_file(directory/'audit.json',canonical(proof)+b'\n')
    ledger.record('slot_audited',dict(proof_sha256=sha(directory/'audit.json'),safe_to_continue=True))
    return proof


def prior_checks(state_dir: Path, ledger: StudyExecutionLedger, slots: tuple[StudySlot,...], *,
                 first_ordinal: int = 1) -> int:
    rate=300
    for state in ledger.states:
        if state.ordinal < first_ordinal or state.phase!='slot_audited':
            continue
        directory=state_dir/f'{state.ordinal:02}'
        proof=document((directory/'audit.json').read_bytes())
        events=[e for e in ledger.journal.events if e['kind']=='slot_audited' and e['ordinal']==state.ordinal]
        require(len(events)==1 and mapping(events[0]['payload'],'audit payload')['proof_sha256']==sha(directory/'audit.json'),'Prior full audit SHA differs')
        require(proof['primary_sha256']==sha(directory/'primary.json')
                and proof['telemetry_sha256']==sha(directory/'telemetry/audit.json')
                and proof['archival_proof_sha256']==sha(directory/'archive/roundtrip.json'),'Prior required gate changed')
        cached_primary(directory,slots[state.ordinal-1],ledger,ordinal=state.ordinal)
        require((directory/'telemetry/receipt.json').is_file(),'Prior telemetry receipt missing; no late replacement query')
        capture_slot(slots[state.ordinal-1],directory/'session',directory/'telemetry')
        archived=verify_archive(directory/'session',directory/'archive',state.session)
        require(archived['archive_sha256']==proof['archival_data_sha256'],'Prior archive differs')
        run=slots[state.ordinal-1].run
        rate=max(rate,math.ceil(archived['raw_bytes']/((run.warmup_s+120)*400)))
    return rate


def guard_previous_cohort(ledger: StudyExecutionLedger) -> None:
    state=ledger.current
    if state is None:
        return
    pods=document(kubectl('get','pods','-l','app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target','-o','json').encode())['items']
    expected={(row[0],row[1]) for row in state.cohort}
    actual:set[tuple[str,str]]=set()
    for pod in pods:
        statuses=pod['status']['containerStatuses']
        require(len(statuses)==1 and statuses[0]['restartCount']==0 and statuses[0]['ready'] is True,
                'Previous cohort restarted/unready outside measured window')
        actual.add((pod['metadata']['uid'],statuses[0]['containerID']))
    require(len(pods)==2 and actual==expected,'Previous target cohort changed before next initialization')


def reconcile_fault(state_dir: Path, prepared: StudySlot, ledger: StudyExecutionLedger) -> None:
    state=ledger.current
    require(state is not None and state.fault is not None and state.phase in ('config_map_attempt','job_attempt','job_receipt'),
        'Only uncertain object/observation faults can be reconciled here')
    if state is None:
        raise ValueError('Missing fault state')
    cm=get('configmap',config_map_name(prepared))
    require(cm is not None,'Uncertain ConfigMap cannot be recreated')
    if cm is None:
        raise ValueError('Missing ConfigMap')
    verify_config_map(prepared.config_map,cm,state.config_map_uid)
    job=get('job',job_name(prepared))
    if state.phase!='config_map_attempt':
        reconcile(prepared.job,job,recorded_uid=state.job_uid,create_intent=True,create_attempted=True)
    path=state_dir/f'reconciliation-{time.time_ns()}.json'
    exact_file(path,canonical(dict(ordinal=state.ordinal,config_map=cm,job=job,at=time.time()))+b'\n')
    ledger.record('execution_remediated',dict(reason='Same actual identities/specs verified read-only; no repeated create',proof_sha256=sha(path)))


def run_one(bundle: Path, seal: Path, state_dir: Path, docker_storage: Path, *, seconds: int=1200, reconcile_only: bool=False) -> str:
    require(state_dir.resolve().is_relative_to(ROOT) and type(seconds) is int and 1<=seconds<=7200,'Workspace state and bounded observation required')
    binding=validate_seal(bundle,seal)
    slots=load_slots(bundle)
    state_dir.mkdir(parents=True,exist_ok=True)
    with Journal(state_dir/'execution.jsonl') as journal:
        ledger=StudyExecutionLedger(journal,binding,contract(slots))
        state=ledger.current
        if reconcile_only:
            require(state is not None,'No active slot to reconcile')
            if state is None:
                raise ValueError('Missing slot')
            reconcile_fault(state_dir,slots[state.ordinal-1],ledger)
            return 'RECONCILED_NO_WRITE'
        try:
            if state is not None:
                require(state.fault is None,'Retained fault requires explicit evidenced remediation')
            if state is None or state.phase=='slot_audited':
                rate=prior_checks(state_dir,ledger,slots)
                ordinal=len(ledger.states)+1
                if ordinal>20:
                    return 'ALL20_AUDITED_RESEARCH_GOAL_STILL_INCOMPLETE'
                guard_previous_cohort(ledger)
                archival_prerequisite()
                capacity(state_dir/f'capacity-{ordinal:02}-{time.time_ns()}.json',docker_storage,ordinal,observed_bytes_per_arrival=rate)
                ledger.record('initialization_requested',dict(session=slots[ordinal-1].run.session))
            state=ledger.current
            if state is None:
                raise ValueError('Missing active slot')
            prepared=slots[state.ordinal-1]
            directory=state_dir/f'{state.ordinal:02}'
            directory.mkdir(exist_ok=True)
            if state.phase=='initialization_requested':
                initial=INITIAL
                if state.ordinal>1:
                    initial=state_dir/f'initial-input-{state.ordinal:02}.json'
                    exact_file(initial,slots[state.ordinal-2].configuration.canonical_bytes+b'\n')
                initialize_pair(bundle,state.ordinal,initial,directory/'initialization',ledger)
            state=ledger.current
            if state is None:
                raise ValueError('Missing initialized state')
            if state.phase not in ('job_receipt','job_terminal','slot_audited'):
                objects(prepared,directory,ledger)
            state=ledger.current
            if state is not None and state.phase=='job_receipt':
                if not observe(prepared,directory,ledger,seconds):
                    return 'LIVE_SAME_UID_RESUME'
            state=ledger.current
            if state is not None and state.phase=='job_terminal':
                finish_audit(prepared,directory,ledger)
            return 'SLOT_AUDITED'
        except BaseException as error:
            if not isinstance(error,(KeyboardInterrupt,SystemExit)) and ledger.current is not None and ledger.current.fault is None:
                ledger.record('execution_fault',dict(reason=type(error).__name__+': '+str(error)))
            raise


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('seal','run','reconcile'))
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--seal',type=Path,required=True)
    parser.add_argument('--state-dir',type=Path)
    parser.add_argument('--docker-storage',type=Path)
    parser.add_argument('--observe-seconds',type=int,default=1200)
    args=parser.parse_args()
    if args.mode=='seal':
        write_seal(args.bundle,args.seal)
    else:
        if args.state_dir is None or args.docker_storage is None:
            raise ValueError('State directory and actual Docker VHD required')
        print(run_one(args.bundle,args.seal,args.state_dir,args.docker_storage,seconds=args.observe_seconds,
                      reconcile_only=args.mode=='reconcile'),flush=True)


if __name__=='__main__':
    main()
