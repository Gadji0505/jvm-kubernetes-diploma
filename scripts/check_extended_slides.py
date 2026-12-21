"""Cross-check slides, presenter notes and PDF against the audited comparisons."""
import re
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pypdfium2 as pdf

from research.resource_tradeoffs import ROOT, SUMMARY, read, report
from scripts.check_extended_manuscript import check, compact

OUT = ROOT / "outputs/extended"


def value(node: ET.Element) -> str:
    return "".join(t.text or "" for t in node.findall(".//{*}t"))


def audit() -> None:
    talk = (OUT / "Доклад.md").read_text(encoding="utf-8").split("\n## ")[1:]
    check(len(talk) == 11, "Unexpected speech structure")
    summary = read(SUMMARY)
    core = {(r["block"], r["method"]): r["resource"] for r in summary["campaigns"]}
    pilot = read(ROOT / "outputs/axis-pilot/summary.json")
    axes = {r["mode"]: r["resource"] for r in pilot["results"]}
    repeat = read(ROOT / "outputs/axis-repeat/search-20261221.json")
    changes = report()["comparisons"]["direct-static"]["median_change_pct"]
    peak = read(SUMMARY.parent / "paired-telemetry.json")["relative_change_pct"]["direct-static"]["memory_peak_mib"]
    windows = [w for c in summary["campaigns"] for w in c["windows"]]
    check(len(windows) == 18 and all(w["scheduled"] == w["succeeded"] == 30000 for w in windows), "Holdouts")
    check(summary["attempts"] == 108 and summary["failed_search_attempts"] == 4, "Budget")
    plan = read(ROOT / "docs/evidence/axis-repeat-plan/plan.json")
    planned = {r["session"] for r in plan["arms"]}
    done = {r["session"] for r in repeat["campaigns"]}
    check(len(done) == 2 and len(planned) == 9 and planned - done == set(repeat["missing"]) & planned,
          "Repeat status")
    with ZipFile(OUT / "Защита.pptx") as deck, pdf.PdfDocument(str(OUT / "Защита.pdf")) as pages:
        check(len(pages) == 11 and deck.testzip() is None, "Damaged presentation")
        for i, section in enumerate(talk, 1):
            notes = ET.fromstring(deck.read(f"ppt/notesSlides/notesSlide{i}.xml"))
            paragraphs = notes.findall(".//{*}p")
            lines = [value(p) for p in paragraphs]
            start = lines.index("Sources")
            check(lines[0] == "Notes" and lines[start-2:start] == ["", ""], "Note sections")
            for n in (0, start):
                check(paragraphs[n].find('.//{*}rPr[@b="1"]') is not None, "Note heading")
            for n, line in enumerate(lines):
                if n not in (0, start) and line:
                    check(paragraphs[n].find(".//{*}buChar") is not None, "Missing bullet")
            if i < 11:
                check(lines[1:start-2] == section.strip().split("\n\n")[1:], f"Speech {i}")
            slide = ET.fromstring(deck.read(f"ppt/slides/slide{i}.xml"))
            text = compact(pages[i-1].get_textpage().get_text_range())
            for element in slide.findall(".//{*}t"):
                check(compact(element.text or "") in text, f"PDF {i} lost {element.text}")
            if i in (8, 9):
                rows = slide.findall(".//{*}tbl/{*}tr")[1:]
                check(len(rows) == 3, "Missing table rows")
                for b, row in enumerate(rows, 1):
                    cells = [value(c) for c in row.findall("{*}tc")]
                    if i == 8:
                        numbers = [core[b, m] for m in ("direct-static", "direct-random", "bo-hybrid")]
                    else:
                        numbers = [axes["bo-hybrid-" + ("jvm-only", "resources-only", "joint")[b-1]]]
                    check(cells[1:1+len(numbers)] == [f"{n:.3f}".replace(".", ",") for n in numbers], "Table data")
            if i == 8:
                for control in summary["paired_comparisons"].values():
                    check(f"{control['median_reduction_pct']:.1f}%".replace(".", ",") in text, "Reduction")
            if i == 10:
                check(f"{changes['cpu_limit_m']:.0f}%" in text and f"{peak['median']:.2f}%".replace(".", ",") in text,
                      "Tradeoffs")
    print("PASS 11 slides, 11 notes, 2 editable tables, PDF text, budget, holdouts and tradeoffs")


if __name__ == "__main__":
    audit()
