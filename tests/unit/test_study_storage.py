"""Real byte roundtrip of an archived session; projection is not a measurement."""
import unittest
import json
import shutil
from pathlib import Path

from analysis.study_storage import archive_session, budget, capacity, inventory_tree, verify_archive
from analysis.warmup_statistics import ROOT
from test_online import scratch_directory


class StudyStorageTests(unittest.TestCase):
    def test_actual_terminal_session_compresses_and_rehydrates_every_source_byte(self):
        source=ROOT/'docs/evidence/phase-7-warmup-v2/02/session'
        before=inventory_tree(source)
        with scratch_directory() as directory:
            output=Path(directory)/'roundtrip'
            result=archive_session(source,output,'warmup-7-b1-cpu-w160')
            self.assertEqual('PASS_LOCAL_ARCHIVE_ROUNDTRIP',result['status'])
            self.assertEqual(before,result['source_files'])
            self.assertEqual(before,inventory_tree(output/'rehydrated'))
            self.assertEqual(before,inventory_tree(source))
            self.assertTrue(result['source_retained'] and result['rehydrated_copy_retained'])
            self.assertLess(result['archive_bytes'],result['raw_bytes'])
            self.assertEqual(result,verify_archive(source,output,'warmup-7-b1-cpu-w160'))
            # Delete only the redundant test copy, after checking the absolute target.
            restored=(output/'rehydrated').resolve()
            self.assertTrue(restored.is_relative_to(Path(directory).resolve()))
            self.assertNotEqual(source.resolve(),restored)
            shutil.rmtree(restored)
            self.assertEqual(result,verify_archive(source,output,'warmup-7-b1-cpu-w160'))
            self.assertEqual(before,inventory_tree(restored))
            with (output/'session.tar.gz').open('r+b') as archive:
                archive.seek(20); prior=archive.read(1); archive.seek(20); archive.write(bytes([prior[0]^1]))
            with self.assertRaisesRegex(ValueError,'Changed archive/source'):
                verify_archive(source,output,'warmup-7-b1-cpu-w160')

    def test_saved_real_capacity_and_archive_proofs_are_bounded_snapshots(self):
        proof=json.loads((ROOT/'docs/evidence/phase-7-study-capacity-current.json').read_bytes())
        self.assertEqual('PASS_CURRENT_FREE_SPACE',proof['status'])
        projection=proof['projection']
        self.assertLess(proof['requested_storage_bytes'],projection['request_raw_projection_bytes'])
        self.assertGreaterEqual(min(proof['workspace_free_bytes'],proof['docker_storage_free_bytes']),projection['host_required_bytes'])
        self.assertGreaterEqual(proof['guest_pv_free_bytes'],projection['guest_required_bytes'])
        roundtrip=json.loads((ROOT/'docs/evidence/phase-7-study-storage-roundtrip.json').read_bytes())
        from analysis.warmup_statistics import sha
        self.assertEqual(roundtrip['archive_sha256'],sha(ROOT/'docs/evidence/phase-7-study-storage-roundtrip.tar.gz'))
        self.assertEqual(11,roundtrip['rehydrated_files'])

    def test_invalid_or_incomplete_source_and_nested_output_fail_without_new_files(self):
        with scratch_directory() as directory:
            root=Path(directory)
            source=root/'source'; source.mkdir()
            with self.assertRaises(ValueError): archive_session(source,root/'missing','unit-session')
            self.assertFalse((root/'missing').exists())
            with self.assertRaises(ValueError): archive_session(source,source/'nested','unit-session')
            self.assertEqual([],list(source.iterdir()))
            with self.assertRaises(ValueError): archive_session(source,root/'bad-session','../unsafe')

    def test_existing_archive_is_preserved_without_recompression(self):
        with scratch_directory() as directory:
            output=Path(directory)/'existing'; output.mkdir()
            retained=output/'session.tar.gz'; retained.write_bytes(b'unit prior archive')
            with self.assertRaises(ValueError):
                archive_session(ROOT/'docs/evidence/phase-7-warmup-v2/02/session',output,'unit-session')
            self.assertEqual(b'unit prior archive',retained.read_bytes())
            self.assertEqual([retained],list(output.iterdir()))

    def test_suffix_budget_accounts_for_all_arrivals_copies_metadata_and_reserved_headroom(self):
        whole=budget(1)
        self.assertEqual(20,whole['remaining_runs'])
        self.assertEqual(4160000,whole['remaining_arrivals'])
        self.assertEqual(1248000000,whole['request_raw_projection_bytes'])
        self.assertEqual(20*32*1024**2,whole['metadata_projection_bytes'])
        self.assertEqual(6*1024**3,whole['reserved_host_headroom_bytes'])
        self.assertGreater(whole['host_required_bytes'],whole['request_raw_projection_bytes']*6+6*1024**3)
        self.assertGreater(budget(1,observed_bytes_per_arrival=600)['host_required_bytes'],whole['host_required_bytes'])
        self.assertEqual(0,budget(21)['remaining_runs'])
        self.assertEqual(6*1024**3,budget(21)['host_required_bytes'])
        self.assertLess(budget(20)['host_required_bytes'],whole['host_required_bytes'])

    def test_invalid_budget_values_do_not_become_small_safe_estimates(self):
        for ordinal in (True,0,22):
            with self.subTest(ordinal=ordinal),self.assertRaises(ValueError): budget(ordinal)
        for rate in (True,0,299,300.5):
            with self.subTest(rate=rate),self.assertRaises(ValueError): budget(1,observed_bytes_per_arrival=rate)

    def test_capacity_output_and_vhd_preconditions_precede_api_access(self):
        with scratch_directory() as directory:
            root=Path(directory); output=root/'capacity.json'
            with self.assertRaises(ValueError): capacity(output,root/'absent.vhdx',1)
            self.assertFalse(output.exists())
            output.write_bytes(b'unit retained capacity proof')
            with self.assertRaises(ValueError): capacity(output,root/'absent.vhdx',1)
            self.assertEqual(b'unit retained capacity proof',output.read_bytes())
