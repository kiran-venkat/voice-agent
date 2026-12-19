"""Document normalisation, applied to every document before ANY chunking strategy. Pure functions.

Normalisation changes how text is written, never where it is cut, so every strategy sees the same
words and evidence labels stay format-neutral (docs/plans/rag.md, slice 3):
- each markdown table becomes one sentence per data row that repeats the column headers
  ("Service: Flu shot; New patient: $40; Returning patient: $35."), each row its own paragraph;
- markdown emphasis and code markers (`**`, `__`, backticks) are dropped;
- headings stay as markdown headings: they are structure, and the `section` strategy splits on
  them. `plain_text()` gives the heading-free running text the `fixed` strategies window over.

PDF text has no markup and no tables (pypdf returns plain lines), so PDF pages pass through
unchanged; their layout heuristics are structure and live in the section chunker.
"""
import re
from dataclasses import dataclass, replace

from knowledge.loaders import Document

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_INLINE_MARKUP = re.compile(r"(\*\*|__|`)")
_BLANK_RUNS = re.compile(r"\n\s*\n(\s*\n)+")


def clean_inline(text: str) -> str:
    """Drop markdown emphasis and code markers that add noise to embeddings, then strip."""
    return _INLINE_MARKUP.sub("", text).strip()


def _cells(line: str) -> list[str]:
    """Split a markdown table line into stripped cell strings."""
    return [c.strip() for c in line.strip().strip("|").split("|")]


def table_to_sentences(lines: list[str]) -> list[str]:
    """Turn a markdown table into one sentence per data row, repeating the headers.

    "| Service | New patient | Returning patient |" + row "| Flu shot | $40 | $35 |"
    becomes "Service: Flu shot; New patient: $40; Returning patient: $35."
    """
    rows = [ln for ln in lines if not _TABLE_SEPARATOR.match(ln)]
    if len(rows) < 2:
        return [clean_inline(" ".join(lines))]
    headers = [clean_inline(h) for h in _cells(rows[0])]
    sentences = []
    for row in rows[1:]:
        values = [clean_inline(v) for v in _cells(row)]
        parts = [
            f"{h}: {v}" for h, v in zip(headers, values, strict=False) if v and v not in {"-", "—"}
        ]
        if parts:
            sentences.append("; ".join(parts).rstrip(".") + ".")
    return sentences


def normalise_markdown(body: str) -> str:
    """Rewrite tables as row sentences (one paragraph each) and drop inline markup; keep headings."""
    out: list[str] = []
    table: list[str] = []

    def flush_table() -> None:
        """Replace the table in progress by its row sentences, fenced by blank lines."""
        if table:
            out.append("")
            out.append("\n\n".join(table_to_sentences(table)))
            out.append("")
            table.clear()

    for line in body.splitlines():
        if _TABLE_LINE.match(line):
            table.append(line)
            continue
        flush_table()
        out.append(_INLINE_MARKUP.sub("", line))
    flush_table()
    return "\n".join(out) + "\n"


def normalise_document(doc: Document) -> Document:
    """The document with its text normalised (markdown body; PDF pages pass through)."""
    if doc.doc_type == "pdf":
        return doc
    return replace(doc, body=normalise_markdown(doc.body))


@dataclass(frozen=True)
class PlainText:
    """Running text of a normalised document, for the fixed-window strategies."""

    text: str
    page_starts: list[int]  # char offset where each PDF page starts ([] for markdown)

    def page_at(self, offset: int) -> int | None:
        """1-based PDF page containing a char offset (None for markdown)."""
        if not self.page_starts:
            return None
        return sum(1 for start in self.page_starts if start <= offset)


def plain_text(doc: Document) -> PlainText:
    """Heading markers removed (heading words kept as a line), blank-line runs collapsed.

    Markdown: "## Physiotherapy" becomes the line "Physiotherapy". PDF: pages joined by a
    blank line, lines stripped, empty lines dropped.
    """
    if doc.doc_type == "pdf":
        parts: list[str] = []
        starts: list[int] = []
        offset = 0
        for page in doc.pages:
            page_text = "\n".join(ln.strip() for ln in page.splitlines() if ln.strip())
            starts.append(offset)
            parts.append(page_text)
            offset += len(page_text) + 2
        return PlainText(text="\n\n".join(parts), page_starts=starts)
    lines = []
    for line in doc.body.splitlines():
        match = _HEADING.match(line)
        lines.append(match.group(2) if match else line)
    text = _BLANK_RUNS.sub("\n\n", "\n".join(lines)).strip()
    return PlainText(text=text, page_starts=[])
