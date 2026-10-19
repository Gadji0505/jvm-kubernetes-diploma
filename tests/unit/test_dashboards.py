from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from build_dashboards import dashboards, DIRECTORY


class DashboardTests(unittest.TestCase):
    def test_committed_artifacts_match_generator_and_have_unique_panels(self):
        sources = dashboards()
        self.assertEqual(3, len(sources))
        self.assertEqual(3, len({d['uid'] for d in sources.values()}))
        for name, dashboard in sources.items():
            self.assertEqual(dashboard, json.loads((DIRECTORY / name).read_text(encoding='utf-8')))
            self.assertEqual(8, len(dashboard['panels']))
            self.assertEqual(8, len({p['id'] for p in dashboard['panels']}))
            self.assertTrue(all(p['description'] and p['targets'] for p in dashboard['panels']))

    def test_quantiles_use_combined_histogram_buckets_and_never_zero_fill(self):
        expressions = [t['expr'] for d in dashboards().values() for p in d['panels'] for t in p['targets']]
        for expression in expressions:
            self.assertNotIn('or vector(0)', expression)
            if 'histogram_quantile' in expression:
                self.assertIn('sum by(pod,le)(rate(', expression)
                self.assertIn('_bucket{', expression)
                self.assertNotIn('avg(', expression)
        missing = next(p for d in dashboards().values() for p in d['panels'] if p['title'] == 'Direct JVM processes missing OTLP data')
        self.assertIn('group by(jvm_run_id)', missing['targets'][0]['expr'])

    def test_direct_and_otlp_paths_are_not_summed_together(self):
        pipeline = dashboards()['telemetry-pipeline.json']
        for panel in pipeline['panels'][:3]:
            self.assertEqual(2, len(panel['targets']))
            direct, otlp = panel['targets']
            self.assertIn('job="target"', direct['expr'])
            self.assertIn('job="target-otel"', otlp['expr'])
            self.assertNotIn('job="target-otel"', direct['expr'])
