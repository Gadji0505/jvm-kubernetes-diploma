"""Actual archived-response cross-checks and explicit synthetic120s vectors.

Unit vectors are not new JVM measurements or evidence of a completed study run.
"""
import copy
import json
import unittest
from pathlib import Path

from analysis.audit_historical_telemetry import audit_reference
from analysis.capture_historical_telemetry import METRICS
from analysis.study_bundle import load_slots
from analysis.study_telemetry import audit_responses, capture_queries, capture_slot, measurement_event, query_plan
from analysis.warmup_statistics import ROOT, sha
from test_online import scratch_directory

ARCHIVE = ROOT / 'docs/evidence/phase-7-historical-telemetry'


def vector(directory, warmup=160, missing_gc=()):
    start, measure, end = 1000., 1000. + warmup, 1120. + warmup
    scope = [dict(name='unit-pod-' + p, uid='unit-uid-' + p, jvm_run_id='unit-jvm-' + p) for p in ('a', 'b')]
    event = dict(warmup=dict(started_at=start, offered_end_at=measure), load=dict(started_at=measure, offered_end_at=end),
                 report=dict(scope=dict(pods=scope)))
    reference = dict(start=start, end=end, measure_start=measure, step=5,
                     pods=[p['name'] for p in scope], jvm_run_ids=[p['jvm_run_id'] for p in scope], queries=[])
    responses = {name:dict(status='success', data=dict(resultType='matrix', result=[])) for name,_ in query_plan(reference)}
    for pod in scope:
        for metric in METRICS:
            if metric in METRICS[1:3] and pod['name'] in missing_gc:
                continue
            labels = dict(__name__=metric, namespace='jvm-opt', job='target', container='target', pod=pod['name'],
                          pod_uid=pod['uid'], jvm_run_id=pod['jvm_run_id'])
            values, ages = [], []
            for i in range(int((end-start)/5) + 1):
                if metric in METRICS[1:3] and i < 2:
                    continue
                value = i*10 if metric == METRICS[0] else i if metric == METRICS[1] else i/1000 if metric == METRICS[2] else 900 if metric == METRICS[3] else 12
                values.append([start+i*5, str(value)])
                ages.append([start+i*5, '1'])
            responses['values']['data']['result'].append(dict(metric=labels, values=values))
            responses[metric+'-age']['data']['result'].append(dict(metric=labels, values=ages))
    for name,query in query_plan(reference):
        path = directory/(name+'.json')
        raw = responses[name]
        path.write_text(json.dumps(raw), encoding='utf-8')
        reference['queries'].append(dict(name=name, query=query, file=path.name, sha256=sha(path), exit_code=0, stderr='',
            series=len(raw['data']['result']), samples=sum(len(s['values']) for s in raw['data']['result']), warnings=[], infos=[]))
    return reference,event


class StudyTelemetryTests(unittest.TestCase):
    def test_actual_current_transport_capture_is_byte_bound_and_explicitly_not_a_run(self):
        root=ROOT/'docs/evidence/phase-7-study-telemetry-transport-check'
        receipt=json.loads((root/'receipt.json').read_bytes())
        proof=json.loads((root/'transport-proof.json').read_bytes())
        self.assertEqual('PASS_READ_ONLY_QUERY_TRANSPORT',proof['status'])
        self.assertIn('NO_WORKLOAD_NO_STUDY_OUTCOME',receipt['scope'])
        self.assertNotIn('ordinal',receipt)
        self.assertEqual(sha(root/'receipt.json'),proof['receipt_sha256'])
        # The transport receipt is pinned to the original capture recipe at fda2a95.
        self.assertEqual('01e0fe7735c55b00ed4daa01b1ff86e71d1c761a9c3ba9b9e94e4ea1a79a32d7',
                         receipt['capture_source_sha256'])
        self.assertEqual(6,len(receipt['queries']))
        self.assertLessEqual(proof['maximum_observed_source_age_s'],30)
        for query in receipt['queries']:
            self.assertEqual(query['sha256'],sha(root/query['file']))

    def test_all_ten_real_archives_match_old_observed_increments_without_mutation(self):
        receipt = json.loads((ARCHIVE/'receipt.json').read_bytes())
        for reference in receipt['references']:
            operations = ROOT/f'docs/evidence/phase-7-warmup-v2/{reference["ordinal"]:02}/session/operations.jsonl'
            original = sha(operations)
            event = measurement_event(operations)
            old = audit_reference(reference, ARCHIVE, event)
            new = audit_responses(reference, ARCHIVE, event)
            self.assertEqual('PASS',new['status'])
            self.assertEqual(30, new['half_window_s'])
            self.assertEqual([],new['unobserved_gc_pods'])
            for metric in METRICS[:3]:
                for interval in ('warmup','measure','first_half','last_half'):
                    self.assertEqual(old['counter_summaries'][metric][interval]['observed_delta_sum'],
                                     new['counter_summaries'][metric][interval]['observed_delta_sum'])
            self.assertEqual(original,sha(operations))

    def test_projected_utc_controls_supplementary_query_binding_and_halves(self):
        with scratch_directory() as directory:
            reference, event = vector(Path(directory))
            event['warmup_window_utc'] = [1000., 1159.99]
            event['report']['query_window_utc'] = [1159.99, 1279.9999]
            reference['measure_start'], reference['end'] = event['report']['query_window_utc']
            result = audit_responses(reference, Path(directory), event)
            self.assertEqual((1000., 1159.99), result['windows']['warmup'])
            self.assertAlmostEqual(60.00495, result['half_window_s'])
            reference['measure_start'] = event['load']['started_at']
            with self.assertRaisesRegex(ValueError, 'Changed time binding'):
                audit_responses(reference, Path(directory), event)

    def test_new120s_windows_have60s_halves_and_no_boundary_extrapolation(self):
        for warmup in (160,640):
            with self.subTest(warmup=warmup),scratch_directory() as directory:
                reference,event = vector(Path(directory),warmup)
                result = audit_responses(reference,Path(directory),event)
                self.assertEqual(120,result['measurement_s'])
                self.assertEqual(60,result['half_window_s'])
                counters=result['counter_summaries'][METRICS[0]]
                self.assertEqual(460,counters['measure']['observed_delta_sum'])
                self.assertEqual([115,115],counters['measure']['observed_spans_s'])
                self.assertEqual(220,counters['first_half']['observed_delta_sum'])
                self.assertEqual(220,counters['last_half']['observed_delta_sum'])
                self.assertEqual([55,55],counters['first_half']['observed_spans_s'])
                self.assertTrue(all(s['missing_grid_points']==2 for s in result['series'] if s['metric']==METRICS[1]))

    def test_wholly_absent_gc_is_unknown_not_zero_and_other_pods_are_retained(self):
        for missing in (('unit-pod-a',),('unit-pod-a','unit-pod-b')):
            with self.subTest(missing=missing),scratch_directory() as directory:
                reference,event=vector(Path(directory),missing_gc=missing)
                result=audit_responses(reference,Path(directory),event)
                self.assertEqual(list(missing),result['unobserved_gc_pods'])
                for metric in METRICS[1:3]:
                    summary=result['counter_summaries'][metric]['measure']
                    self.assertIsNone(summary['observed_delta_sum'])
                    self.assertFalse(summary['complete_cohort'])
                self.assertEqual(460,result['counter_summaries'][METRICS[0]]['measure']['observed_delta_sum'])

    def test_rehashed_staleness_foreign_uid_reset_missing_grid_and_unpaired_gc_fail(self):
        for damage in ('stale','foreign','reset','grid','gc_pair','process'):
            with self.subTest(damage=damage),scratch_directory() as directory:
                root=Path(directory)
                reference,event=vector(root)
                name=METRICS[0]+'-age' if damage=='stale' else 'values'
                q=next(q for q in reference['queries'] if q['name']==name)
                path=root/q['file']; raw=json.loads(path.read_bytes())
                series=raw['data']['result']
                if damage=='stale': series[0]['values'][0][1]='31'
                elif damage=='foreign': series[0]['metric']['pod_uid']='unit-foreign'
                elif damage=='reset': series[0]['values'][2][1]='0'
                elif damage=='grid': series[0]['values'].pop()
                elif damage=='gc_pair': raw['data']['result']=[s for s in series if s['metric']['__name__']!=METRICS[2]]
                else: next(s for s in series if s['metric']['__name__']==METRICS[3])['values'][1][1]='901'
                path.write_text(json.dumps(raw),encoding='utf-8')
                q.update(sha256=sha(path),series=len(raw['data']['result']),samples=sum(len(s['values']) for s in raw['data']['result']))
                with self.assertRaises(ValueError): audit_responses(reference,root,event)

    def test_capture_preconditions_precede_any_request_or_new_file(self):
        with scratch_directory() as directory:
            root=Path(directory)
            reference,event=vector(root)
            before={p.name:p.read_bytes() for p in root.iterdir()}
            with self.assertRaises(ValueError): capture_queries(reference,root)
            bad=copy.deepcopy(reference); bad['jvm_run_ids'][0]='unit|.*'
            with self.assertRaises(ValueError): capture_queries(bad,root/'unsafe')
            self.assertFalse((root/'unsafe').exists())
            self.assertEqual(before,{p.name:p.read_bytes() for p in root.iterdir()})

    def test_wrong_slot_policy_cannot_start_capture(self):
        prepared=load_slots(ROOT/'docs/evidence/phase-7-cpu-followup-prepared.zip')[0]
        with scratch_directory() as directory:
            output=Path(directory)/'not-created'
            with self.assertRaisesRegex(ValueError,'Frozen slot policy differs'):
                capture_slot(prepared,ROOT/'docs/evidence/phase-7-warmup-v2/02/session',output)
            self.assertFalse(output.exists())
