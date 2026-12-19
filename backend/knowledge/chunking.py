"""Structure-aware ("section") chunking. Pure functions: no I/O, no model loading.

Rules:
- Markdown is split on headings; each chunk belongs to one heading path.
- A section that is over the token cap is split on paragraph boundaries. Only a single
  paragraph that is itself over the cap is split further, on sentence boundaries.
- Each markdown table row becomes one sentence that repeats the column headers, so a
  table split across chunks never loses its headers.
- Every chunk is prefixed with "<title> > <heading path>: " so a chunk that only says
  "$95 per session" still names the service.
- PDFs have no markup; headings are guessed from line layout (see _pdf_paragraphs),
  the heading path is "Page N > <heading>", and the page number goes in metadata.

Token counts come from the `count_tokens` callable that the caller passes in (the
embedding model's own tokenizer in production, special tokens included), so the cap
is measured in the same units the model truncates at.
"""
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from knowledge.loaders import Document

logger = logging.getLogger(__name__)

TokenCounter = Callable[[str], int]
SECTION_STRATEGY = "section"

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
# A currency amount: $95, $1,200.00, 95 dollars, USD 40.
_PRICE = re.compile(r"\$\s?\d|\b\d[\d,]*(\.\d+)?\s?(dollars?|USD)\b|\bUSD\s?\d", re.IGNORECASE)
# Sentence end: . ! ? followed by whitespace and an upper-case letter, digit, $ or quote.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9$\"'(])")


@dataclass(frozen=True)
class Chunk:
    """One chunk ready to embed: text already carries its title/heading prefix."""

    chunk_index: int
    heading_path: str
    text: str
    token_count: int
    metadata: dict = field(default_factory=dict)


@dataclass
class _Section:
    """Heading path plus the content units (paragraphs or table-row sentences) under it."""

    heading_path: str
    units: list[str]
    page: int | None = None


def has_price(text: str) -> bool:
    """True when the text contains a currency amount."""
    return bool(_PRICE.search(text))


def _cells(line: str) -> list[str]:
    """Split a markdown table line into stripped cell strings."""
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _clean_inline(text: str) -> str:
    """Drop markdown emphasis and code markers that add noise to embeddings."""
    return re.sub(r"(\*\*|__|`)", "", text).strip()


def table_to_sentences(lines: list[str]) -> list[str]:
    """Turn a markdown table into one sentence per data row, repeating the headers.

    "| Service | New patient | Returning patient |" + row "| Flu shot | $40 | $35 |"
    becomes "Service: Flu shot; New patient: $40; Returning patient: $35."
    """
    rows = [ln for ln in lines if not _TABLE_SEPARATOR.match(ln)]
    if len(rows) < 2:
        return [_clean_inline(" ".join(lines))]
    headers = [_clean_inline(h) for h in _cells(rows[0])]
    sentences = []
    for row in rows[1:]:
        values = [_clean_inline(v) for v in _cells(row)]
        parts = [
            f"{h}: {v}" for h, v in zip(headers, values, strict=False) if v and v not in {"-", "—"}
        ]
        if parts:
            sentences.append("; ".join(parts).rstrip(".") + ".")
    return sentences


def _split_blocks(lines: list[str]) -> list[str]:
    """Group section lines into units: paragraphs/lists by blank line; tables row by row."""
    units: list[str] = []
    buf: list[str] = []
    table: list[str] = []

    def flush_buf() -> None:
        """Close the current paragraph."""
        if buf:
            text = _clean_inline("\n".join(buf))
            if text:
                units.append(text)
            buf.clear()

    def flush_table() -> None:
        """Close the current table."""
        if table:
            units.extend(table_to_sentences(table))
            table.clear()

    for line in lines:
        if _TABLE_LINE.match(line):
            flush_buf()
            table.append(line)
        elif not line.strip():
            flush_buf()
            flush_table()
        else:
            flush_table()
            buf.append(line.rstrip())
    flush_buf()
    flush_table()
    return units


def parse_markdown_sections(title: str, body: str) -> list[_Section]:
    """Split a markdown body into sections keyed by heading path."""
    sections: list[_Section] = []
    stack: list[tuple[int, str]] = []
    current: list[str] = []

    def close() -> None:
        """Store the lines gathered under the current heading path."""
        units = _split_blocks(current)
        if units:
            path = " > ".join(h for _, h in stack)
            sections.append(_Section(heading_path=path, units=units))
        current.clear()

    for line in body.splitlines():
        match = _HEADING.match(line)
        if not match:
            current.append(line)
            continue
        close()
        level, heading = len(match.group(1)), _clean_inline(match.group(2))
        while stack and stack[-1][0] >= level:
            stack.pop()
        if heading.lower() != title.lower():  # a leading "# <title>" would repeat the prefix
            stack.append((level, heading))
    close()
    return sections


def _pdf_paragraphs(page_text: str) -> list[tuple[list[str], str]]:
    """Rebuild (headings, paragraph) pairs from extracted PDF text (layout heuristic).

    pypdf returns one line per rendered line and no blank lines, so: a line clearly
    shorter than the page's longest line ends a paragraph; a short line without
    punctuation at a paragraph start is treated as a heading for the paragraph after it.
    No font information is used, so this is a heuristic, not real structure.
    """
    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
    if not lines:
        return []
    width = max(len(ln) for ln in lines)
    paragraphs: list[tuple[list[str], str]] = []
    headings: list[str] = []
    buf: list[str] = []

    def close() -> None:
        """Emit the paragraph in progress with the headings seen just before it."""
        if buf:
            paragraphs.append((list(headings), " ".join(buf)))
            headings.clear()
            buf.clear()

    for line in lines:
        short = len(line) < 0.7 * width
        heading_like = short and len(line.split()) <= 10 and not re.search(r"[.!?:;,]$", line)
        if heading_like and buf and re.search(r"[.!?]$", buf[-1]):
            close()  # previous paragraph ended on a full-width line
        if heading_like and not buf:
            headings.append(line)
            continue
        buf.append(line)
        if short:
            close()
    close()
    if headings:  # trailing headings with no text after them on this page
        paragraphs.append((list(headings), ""))
    return paragraphs


def pdf_sections(title: str, pages: list[str]) -> list[_Section]:
    """Group PDF paragraphs into sections: 'Page N' or 'Page N > <detected heading>'."""
    sections: list[_Section] = []
    for page_no, page_text in enumerate(pages, start=1):
        current: _Section | None = None
        for headings, text in _pdf_paragraphs(page_text):
            named = [h for h in headings if h.lower() != title.lower()]
            if current is None or named:
                path = f"Page {page_no} > {named[-1]}" if named else f"Page {page_no}"
                current = _Section(heading_path=path, units=[], page=page_no)
                sections.append(current)
            if text:
                current.units.append(text)
    return [s for s in sections if s.units]


def prefix_for(title: str, heading_path: str) -> str:
    """Contextual header put in front of every chunk."""
    return f"{title} > {heading_path}: " if heading_path else f"{title}: "


def split_sentences(text: str) -> list[str]:
    """Split a paragraph into sentences (simple rule-based splitter)."""
    return [s for s in _SENTENCE_END.split(text) if s.strip()]


def _fit_units(units: list[str], prefix: str, count_tokens: TokenCounter, max_tokens: int) -> list[str]:
    """Break any unit that alone exceeds the cap into sentences (or, last resort, words)."""
    fitted: list[str] = []
    for unit in units:
        if count_tokens(prefix + unit) <= max_tokens:
            fitted.append(unit)
            continue
        for sentence in split_sentences(unit):
            if count_tokens(prefix + sentence) <= max_tokens:
                fitted.append(sentence)
                continue
            logger.warning("Sentence over %d tokens; splitting on words: %.60s", max_tokens, sentence)
            words, piece = sentence.split(), ""
            for word in words:
                candidate = f"{piece} {word}".strip()
                if piece and count_tokens(prefix + candidate) > max_tokens:
                    fitted.append(piece)
                    candidate = word
                piece = candidate
            if piece:
                fitted.append(piece)
    return fitted


def _pack(units: list[str], prefix: str, count_tokens: TokenCounter, max_tokens: int) -> list[str]:
    """Greedily join consecutive units into bodies that stay under the cap with the prefix."""
    bodies: list[str] = []
    current: list[str] = []
    for unit in _fit_units(units, prefix, count_tokens, max_tokens):
        candidate = "\n\n".join([*current, unit])
        if current and count_tokens(prefix + candidate) > max_tokens:
            bodies.append("\n\n".join(current))
            current = [unit]
        else:
            current.append(unit)
    if current:
        bodies.append("\n\n".join(current))
    return bodies


def _chunks_from_sections(
    title: str, sections: list[_Section], count_tokens: TokenCounter, max_tokens: int
) -> list[Chunk]:
    """Pack each section's units into chunks and number them in document order."""
    chunks: list[Chunk] = []
    for section in sections:
        prefix = prefix_for(title, section.heading_path)
        for body in _pack(section.units, prefix, count_tokens, max_tokens):
            text = prefix + body
            meta: dict = {"has_price": has_price(body)}
            if section.page is not None:
                meta["page"] = section.page
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    heading_path=section.heading_path,
                    text=text,
                    token_count=count_tokens(text),
                    metadata=meta,
                )
            )
    return chunks


def chunk_markdown(title: str, body: str, count_tokens: TokenCounter, max_tokens: int) -> list[Chunk]:
    """Section-chunk a markdown body."""
    return _chunks_from_sections(title, parse_markdown_sections(title, body), count_tokens, max_tokens)


def chunk_pdf_pages(title: str, pages: list[str], count_tokens: TokenCounter, max_tokens: int) -> list[Chunk]:
    """Section-chunk PDF pages; sections never cross a page, so each chunk has one page."""
    return _chunks_from_sections(title, pdf_sections(title, pages), count_tokens, max_tokens)


def chunk_document(
    doc: Document, count_tokens: TokenCounter, max_tokens: int, strategy: str = SECTION_STRATEGY
) -> list[Chunk]:
    """Chunk a loaded Document with the named strategy."""
    if strategy != SECTION_STRATEGY:
        raise ValueError(f"Unknown chunking strategy '{strategy}' (slice 1 has only 'section')")
    if doc.doc_type == "pdf":
        return chunk_pdf_pages(doc.title, doc.pages, count_tokens, max_tokens)
    return chunk_markdown(doc.title, doc.body, count_tokens, max_tokens)
