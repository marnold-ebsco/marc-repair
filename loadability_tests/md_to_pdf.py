"""Render the plain-language report (a small Markdown subset) to PDF with reportlab.

Usage: .venv/bin/python loadability_tests/md_to_pdf.py <in.md> <out.pdf>
Supports #/##/### headings (with in-document links from the contents list), bullets, numbered contents
lines, pipe tables, paragraphs, **bold** and `code`.
"""

from __future__ import annotations

import re
import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

SS = getSampleStyleSheet()
BODY = ParagraphStyle("b", parent=SS["BodyText"], fontSize=10, leading=13)
CELL = ParagraphStyle("c", parent=BODY, fontSize=8.5, leading=10.5)
QUOTE_INDENT = 18
SUB = ParagraphStyle("sub", parent=BODY, leftIndent=24)
H = {1: ParagraphStyle("h1", parent=SS["Title"], fontSize=19, leading=23, alignment=0),
     2: ParagraphStyle("h2", parent=SS["Heading2"], spaceBefore=14),
     3: ParagraphStyle("h3", parent=SS["Heading3"], spaceBefore=8)}


def slug(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"\s", "-", s)


def inline(text: str) -> str:
    out = escape(text)
    out = re.sub(r"\[([^\]]+)\]\(#([^)]+)\)", r'<a href="#\2" color="blue">\1</a>', out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return re.sub(r"`([^`]+)`", r'<font face="Courier" size="8.5">\1</font>', out)


def convert(src: str, dst: str) -> None:
    raw = open(src, encoding="utf-8").read().split("\n")
    # a leading "> " marks an indented subsection body; "    - " is a nested contents line
    quoted = [bool(re.match(r">( |$)", r)) for r in raw]
    lines = [re.sub(r"^> ?", "", r) if q else r for r, q in zip(raw, quoted)]
    story, i = [], 0
    while i < len(lines):
        ln = lines[i]
        ind = QUOTE_INDENT if quoted[i] else 0
        m = re.match(r"(#{1,3}) (.*)", ln)
        if m:
            lvl, txt = len(m.group(1)), m.group(2)
            story.append(Paragraph(f'<a name="{slug(txt)}"/>' + inline(txt), H[lvl]))
        elif ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                if not re.match(r"\|[-|\s]+\|?$", lines[i]):
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split(" | ")])
                i += 1
            data = [[Paragraph(inline(c), CELL) for c in r] for r in rows]
            w = (letter[0] - 1.5 * inch - ind) / len(rows[0])
            t = Table(data, colWidths=[w] * len(rows[0]), repeatRows=1, hAlign="RIGHT" if ind else "CENTER")
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story += [t, Spacer(1, 6)]
            continue
        elif ln.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(ListItem(Paragraph(inline(lines[i][2:]), BODY)))
                i += 1
            story.append(ListFlowable(items, bulletType="bullet", leftIndent=14 + ind))
            continue
        elif re.match(r"\d+\. ", ln):
            story.append(Paragraph(inline(ln), BODY))
        elif re.match(r"\s+- ", ln):
            story.append(Paragraph(inline(ln.strip()[2:]), SUB))
        elif ln.strip():
            story.append(Paragraph(inline(ln), ParagraphStyle("q", parent=BODY, leftIndent=ind) if ind else BODY))
        else:
            story.append(Spacer(1, 4))
        i += 1
    SimpleDocTemplate(dst, pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                      topMargin=0.75 * inch, bottomMargin=0.75 * inch,
                      title="Why MARC records fail FOLIO Data Import").build(story)


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
    print("wrote", sys.argv[2])
