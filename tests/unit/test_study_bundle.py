"""Prepared bundle reconstruction and self-consistent corrupted ZIP rejection."""
import hashlib
import json
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

from analysis.study_bundle import contract, document, load_slots
from analysis.warmup_statistics import ROOT, sha
from test_online import scratch_directory

BUNDLE = ROOT / 'docs/evidence/phase-7-cpu-followup-prepared.zip'


def corrupted(destination, mutate):
    with zipfile.ZipFile(BUNDLE) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    index = json.loads(files['index.json'])
    mutate(files, index)
    index['files_sha256'] = {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items() if name != 'index.json'}
    files['index.json'] = json.dumps(index).encode()
    with zipfile.ZipFile(destination, 'x') as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)


def change_document(files, name, change):
    value = json.loads(files[name])
    change(value)
    files[name] = json.dumps(value).encode()


class StudyBundleTests(unittest.TestCase):
    def test_actual_complete_bundle_reconstructs_policies_manifests_and_contract(self):
        original = BUNDLE.read_bytes()
        slots = load_slots(BUNDLE)
        binding = contract(slots)
        self.assertEqual(20, binding.expected_count)
        self.assertEqual(20, len({s.job['metadata']['name'] for s in slots}))
        self.assertEqual(sha(BUNDLE), slots[0].archive_sha256)
        for slot in slots:
            self.assertEqual(slot.run.cpu_limit_m, slot.configuration.execution.controller.baseline.cpu_limit_m)
            self.assertEqual(slot.run.session, slot.job['metadata']['labels']['jvm-opt/session'])
        self.assertEqual(original, BUNDLE.read_bytes())
        with self.assertRaises(ValueError):
            contract(slots[::-1])
        with self.assertRaises(ValueError):
            contract((replace(slots[0], archive_sha256='0' * 64), *slots[1:]))

    def test_rehashed_schedule_reordering_and_boolean_metadata_are_rejected(self):
        changes = [lambda d: d['runs'].reverse(), lambda d: d['runs'][0].update(ordinal=True),
                   lambda d: d.update(physical_attempts=21), lambda d: d.update(schema=True)]
        for index, change in enumerate(changes):
            with self.subTest(index=index), scratch_directory() as directory:
                path = Path(directory) / 'bad.zip'
                corrupted(path, lambda files, _: change_document(files, 'schedule.json', change))
                with self.assertRaises(ValueError):
                    load_slots(path)

    def test_rehashed_manifest_and_policy_corruption_cannot_redefine_treatment(self):
        for kind in ('job', 'config'):
            with self.subTest(kind=kind), scratch_directory() as directory:
                path = Path(directory) / 'bad.zip'
                def mutate(files, index):
                    name = index['runs'][0]['job_file' if kind == 'job' else 'config_file']
                    def change(value):
                        if kind == 'job':
                            value['items'][1]['spec']['template']['spec']['containers'][0]['image'] = 'unit-unpinned'
                        else:
                            value['execution']['controller']['baseline']['cpu_limit_m'] = 1000
                    change_document(files, name, change)
                corrupted(path, mutate)
                with self.assertRaises(ValueError):
                    load_slots(path)

    def test_rehashed_protocol_extra_paths_and_index_changes_are_rejected(self):
        mutations = [lambda f, i: f.update({'protocol.md': f['protocol.md'] + b'changed'}),
            lambda f, i: f.update({'../unit-path': b'unit'}),
            lambda f, i: i.update(image='unit-unpinned'), lambda f, i: i.update(schema=True),
            lambda f, i: i.update(producer_sha256='0' * 64), lambda f, i: i['runs'].reverse()]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index), scratch_directory() as directory:
                path = Path(directory) / 'bad.zip'
                corrupted(path, mutate)
                with self.assertRaises(ValueError):
                    load_slots(path)

    def test_json_ambiguity_is_rejected_before_source_binding(self):
        for raw in (b'{"schema":1,"schema":1}', b'{"value":NaN}', b'{"value":Infinity}', b'[]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                document(raw)


if __name__ == '__main__':
    unittest.main()
