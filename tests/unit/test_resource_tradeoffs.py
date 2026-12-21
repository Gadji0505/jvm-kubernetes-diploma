import re
import unittest

from research.resource_tradeoffs import ROOT, SUMMARY, contrast, read, report


class TradeoffTests(unittest.TestCase):
    def test_published_comparison_and_table(self) -> None:
        result = report()
        self.assertEqual(result, read(SUMMARY.parent / "resource-tradeoffs.json"))
        groups = result["comparisons"]
        self.assertEqual(groups["direct-static"]["median_change_pct"], dict(
            cpu_request_m=-30, memory_request_mib=-25, cpu_limit_m=60, memory_limit_mib=0))
        data = read(SUMMARY)
        chapter = (ROOT / "thesis/04_experiments_and_results.md").read_text(encoding="utf-8").split("## 4.53 ")[1]
        for control, label in (("direct-static", "Фиксированные настройки"), ("direct-random", "Случайный поиск")):
            pairs = data["paired_comparisons"][control]["pairs"]
            for row, pair in zip(groups[control]["blocks"], pairs, strict=True):
                self.assertAlmostEqual(row["cpu_contribution"] + row["memory_contribution"],
                                       pair["resource_difference"])
                self.assertEqual(row["block"], pair["block"])
                cells = [f"{x:+d}" if x else "0" for x in row["delta"].values()]
                self.assertIn("| " + " | ".join([label, str(row["block"]), *cells]) + " |", chapter)

    def test_invalid_evidence(self) -> None:
        for key, value in (("resource", 0), ("validation_pass", False), ("windows", [])):
            data = read(SUMMARY)
            data["campaigns"][0][key] = value
            with self.assertRaises(ValueError):
                contrast(data)
        data = read(SUMMARY)
        data["campaigns"][1]["windows"][0] = data["campaigns"][0]["windows"][0]
        with self.assertRaisesRegex(ValueError, "holdout"):
            contrast(data)

    def test_chapter_links_and_anchors(self) -> None:
        for name in ("00_title_and_toc.md", "01_intro.md", "05_conclusion.md"):
            path = ROOT / "thesis" / name
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                relative, _, anchor = link.partition("#")
                target = path.parent / relative
                self.assertTrue(target.is_file(), link)
                if anchor:
                    headings = re.findall(r"^## (.+)$", target.read_text(encoding="utf-8"), flags=re.M)
                    self.assertIn(anchor, [h.lower().replace(".", "").replace(" ", "-") for h in headings])
