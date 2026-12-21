"""Verify the saved Word edition and its Microsoft Word PDF export."""
import re
import warnings
from tempfile import TemporaryDirectory
from pathlib import Path
from zipfile import ZipFile

import pypdfium2 as pdf
from docx import Document

from scripts.build_extended_manuscript import FILE, build


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def verify() -> None:
    with ZipFile(FILE) as package:
        check(package.testzip() is None, "DOCX integrity")
    doc = Document(FILE)
    heads = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    entries = [p.text.split("\t") for p in doc.paragraphs if p.style.name.lower() == "toc 1"]
    check(len(heads) == 7 and [line[0] for line in entries] == heads, "Contents mismatch")
    check(len(doc._element.xpath(".//m:oMath")) == 12, "Lost Word equations")
    check(len(doc.inline_shapes) == 1 and len(doc.tables) == 6, "Missing exhibits")
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "rebuilt.docx"
        build(target)
        source = Document(target)
        def prose(d):
            return [compact(p.text) for p in d.paragraphs if p.text and p.style.name.lower() != "toc 1"]
        check(prose(source) == prose(doc), "Manuscript diverged from builder")
        def cells(d):
            return [[c.text for c in t._cells] for t in d.tables]
        check(cells(source) == cells(doc), "Changed table data")
    with pdf.PdfDocument(str(FILE.with_suffix(".pdf"))) as pages:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            text = [compact(page.get_textpage().get_text_range()) for page in pages]
    for title, pos in entries:
        check(compact(title) in text[int(pos)-1], f"Wrong page for {title}")
    body = "".join(text)
    for value in ("27,5 %", "13,2 %", "28,35 %", "540 000", "97,80 %", "97,50 %",
                  "Физических результатов этой серии пока нет", "60 %"):
        check(compact(value) in body, "Missing statement " + value)
    for marker in ("—", "Ошибка! Источник", "Error! Bookmark", "4.53", "$$", "§4.46", "](../"):
        check(compact(marker) not in body, "Unresolved markup " + marker)
    check(all(len(t) > 85 for t in text), "Nearly empty page")
    print(f"PASS {len(text)} pages, {len(entries)} entries, 6 tables, 12 math objects, 1 figure")


if __name__ == "__main__":
    verify()
