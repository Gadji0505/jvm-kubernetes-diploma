"""Actual legacy proof replay plus clearly synthetic variable-limit metadata cases.

Modified copies and regenerated test journals are unit vectors, never evidence
of a live 2000m rollout or a measured performance result.
"""
import copy
import hashlib
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.study_initialization import cohort, resources, verify_initialization
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import ContainerResources
from jvm_optimizer.rollout import configured_spec
from test_online import scratch_directory

BASE = Configuration(128, 512, 500, 1000, 512, 1024)
SOURCE = ROOT / 'docs/evidence/phase-7-warmup-v2/01/initialization'
NAMES = ('operator-192-report.json', 'operator-128-report.json', 'after-128-report.json',
         'operator-192.jsonl', 'operator-128.jsonl')


def snapshot_configuration(snapshot, configuration):
    for pod in snapshot['pods']:
        pod['desired_resources'] = resources(configuration)
        pod['applied_resources'] = resources(configuration)
        api = ContainerResources(**resources(configuration)).to_api()
        pod['raw_pod']['spec']['containers'][0]['resources'] = copy.deepcopy(api)
        pod['raw_pod']['status']['containerStatuses'][0]['resources'] = copy.deepcopy(api)
        pod['available_processors'] = configuration.cpu_limit_m // 1000
        pod['raw_configuration']['availableProcessors'] = pod['available_processors']


def write_vectors(destination, initial=BASE, desired=BASE):
    intermediate = replace(desired, xms_mib=192)
    reports = [json.loads((SOURCE / name).read_bytes()) for name in NAMES[:2]]
    for index, report in enumerate(reports):
        old, new = (initial, intermediate)[index], (intermediate, desired)[index]
        report['desired'] = new.to_dict()
        config_name = 'operator-' + str(new.xms_mib) + '-config.json'
        config = json.loads((SOURCE / config_name).read_bytes())
        config['execution']['controller']['baseline'] = new.to_dict()
        config['execution']['space']['axes'][3]['high'] = 2000
        config_path = destination / config_name
        config_path.write_text(json.dumps(config), encoding='utf-8')
        snapshot_configuration(report['before'], old)
        snapshot_configuration(report['after'], new)
        (destination / NAMES[index]).write_text(json.dumps(report), encoding='utf-8')
        events = [json.loads(line)['event'] for line in (SOURCE / NAMES[3 + index]).read_bytes().splitlines()]
        with Journal(destination / NAMES[3 + index]) as journal:
            for event in events:
                if event['kind'] == 'research_baseline_initialization':
                    event['before'], event['desired'] = report['before'], report['desired']
                    event['configuration_sha256'] = hashlib.sha256(config_path.read_bytes()).hexdigest()
                elif event['kind'] == 'research_baseline_ready':
                    event['actual'] = report['after']
                elif event['kind'] == 'rollout_trial_begin':
                    event['before'] = report['before']
                if event['kind'] in ('rollout_trial_begin', 'rollout_write_pending'):
                    intent = event['intent']
                    intent['previous'], intent['candidate'] = old.to_dict(), new.to_dict()
                    for field, expected in [('baseline_spec', old), ('candidate_spec', new), ('rollback_spec', old)]:
                        intent[field] = configured_spec(intent[field], 'target', expected)
                journal.append(event)
    final = json.loads((SOURCE / NAMES[2]).read_bytes())
    final['baseline'] = desired.to_dict()
    for pod in final['pods']:
        pod['resources'] = resources(desired)
        pod['cpu_quota'] = desired.cpu_limit_m * pod['cpu_period'] // 1000
        pod['configuration']['availableProcessors'] = desired.cpu_limit_m // 1000
    (destination / NAMES[2]).write_text(json.dumps(final), encoding='utf-8')


class StudyInitializationTests(unittest.TestCase):
    def verify(self, directory, initial=BASE, desired=BASE):
        return verify_initialization(*(directory / name for name in NAMES), initial=initial, desired=desired,
            configuration_paths=(directory / 'operator-192-config.json', directory / 'operator-128-config.json'))

    def test_all_thirty_actual_legacy_initializations_pass_without_mutation(self):
        for ordinal in range(1, 31):
            directory = SOURCE.parents[1] / f'{ordinal:02}' / 'initialization'
            before = {(directory / name): (directory / name).read_bytes() for name in (*NAMES, 'operator-192-config.json', 'operator-128-config.json')}
            result = self.verify(directory)
            self.assertEqual('PASS', result['status'])
            self.assertEqual([1, 1], result['available_processors'])
            self.assertTrue(all(path.read_bytes() == raw for path, raw in before.items()))

    def test_metadata_only_transitions_1000_to_2000_and_back(self):
        for initial, desired in [(BASE, replace(BASE, cpu_limit_m=2000)), (replace(BASE, cpu_limit_m=2000), BASE)]:
            with self.subTest(initial=initial.cpu_limit_m), scratch_directory() as directory:
                root = Path(directory)
                write_vectors(root, initial, desired)
                result = self.verify(root, initial, desired)
                self.assertEqual(desired.to_dict(), result['desired'])
                self.assertEqual([desired.cpu_limit_m // 1000] * 2, result['available_processors'])

    def test_wrong_explicit_before_or_after_configuration_rejected(self):
        with scratch_directory() as directory:
            root = Path(directory)
            desired = replace(BASE, cpu_limit_m=2000)
            write_vectors(root, BASE, desired)
            for initial, target in [(desired, desired), (BASE, BASE)]:
                with self.subTest(initial=initial), self.assertRaises(ValueError):
                    self.verify(root, initial, target)

    def test_final_kernel_and_processor_binding_rejected(self):
        for damage in ('quota', 'boolean_period', 'processors', 'oom'):
            with self.subTest(damage=damage), scratch_directory() as directory:
                root = Path(directory); desired = replace(BASE, cpu_limit_m=2000)
                write_vectors(root, BASE, desired)
                path = root / NAMES[2]
                final = json.loads(path.read_bytes())
                pod = final['pods'][0]
                if damage == 'quota':
                    pod['cpu_quota'] = 100000
                elif damage == 'boolean_period':
                    pod['cpu_period'], pod['cpu_quota'] = True, 2
                elif damage == 'processors':
                    pod['configuration']['availableProcessors'] = 1
                else:
                    pod['kernel_memory_events'] = 'oom 0\noom_kill 1\n'
                path.write_text(json.dumps(final), encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.verify(root, BASE, desired)

    def test_report_journal_and_cohort_corruption_fail_closed(self):
        for damage in ('desired', 'heap', 'uid', 'journal', 'policy_sha', 'operation'):
            with self.subTest(damage=damage), scratch_directory() as directory:
                root = Path(directory); write_vectors(root)
                if damage == 'journal':
                    path = root / NAMES[3]
                    path.write_bytes(path.read_bytes().replace(b'accepted', b'rejected', 1))
                elif damage == 'policy_sha':
                    path = root / 'operator-192-config.json'
                    path.write_bytes(path.read_bytes() + b'\n')
                else:
                    path = root / NAMES[0]
                    report = json.loads(path.read_bytes())
                    if damage == 'desired': report['desired']['cpu_limit_m'] = 2000
                    elif damage == 'heap': report['after']['pods'][0]['initial_heap_bytes'] = 128 * 1024**2
                    elif damage == 'uid': report['after']['pods'][0]['raw_pod']['metadata']['uid'] = 'unit-wrong'
                    else: report['operation_id'] = 'unit-wrong-operation'
                    path.write_text(json.dumps(report), encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.verify(root)

    def test_fresh_oom_and_gc_are_checked_in_snapshot(self):
        snapshot = json.loads((SOURCE / NAMES[0]).read_bytes())['after']
        expected = replace(BASE, xms_mib=192)
        self.assertEqual(2, len(cohort(snapshot, expected, clean=True)))
        for damage in ('restart', 'collector', 'memory'):
            changed = copy.deepcopy(snapshot)
            if damage == 'restart':
                changed['pods'][0]['restarts'] = 1
                changed['pods'][0]['raw_pod']['status']['containerStatuses'][0]['restartCount'] = 1
            elif damage == 'collector': changed['pods'][0]['raw_configuration']['collectors'] = ['ZGC']
            else: changed['pods'][0]['memory_events']['oom_kills'] = 1
            with self.subTest(damage=damage), self.assertRaises(ValueError):
                cohort(changed, expected, clean=True)


if __name__ == '__main__':
    unittest.main()
