"""Chunking strategies, registered by name. Pure functions: no I/O, no model loading.

Every strategy receives a document that `knowledge.normalise` has already normalised (tables
are row sentences, inline markup is gone), so the strategies differ only in where they cut and
whether a contextual header is prepended (docs/plans/rag.md, slice 3):

- `section`: split on markdown headings; each chunk belongs to one heading path. A section over
  the token cap is split on paragraph boundaries; only a single paragraph that is itself over the
  cap is split further, on sentence boundaries. Every chunk is prefixed with
  "<title> > <heading path>: " so a chunk that only says "$95 per session" still names the
  service. PDFs have no markup; headings are guessed from line layout (see _pdf_paragraphs),
  the heading path is "Page N > <heading>", and the page number goes in metadata.
- `section_min`: `section`, then every chunk under SECTION_MIN_TOKENS is merged forward into
  the next chunk of the same document (backward if it is the last, or if forward would break
  the cap). Merged chunks keep each part's own header.
- `fixed`: FIXED_WINDOW_TOKENS windows with FIXED_OVERLAP_TOKENS overlap over the normalised
  running text (heading words kept as plain lines, no header prefix, headings not boundaries).
  Window edges are moved back to the nearest whitespace so a word is never cut in two.
- `fixed_titled`: `fixed` plus a "<doc title>: " prefix, counted inside the window.

Token counts come from the `count_tokens` callable that the caller passes in (the
embedding model's own tokenizer in production, special tokens included), so the cap
is measured in the same units the model truncates at.
"""
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from knowledge.loaders import Document
from knowledge.normalise import normalise_document, plain_text

logger = logging.getLogger(__name__)

TokenCounter = Callable[[str], int]
# Character (start, end) of every token of a text, special tokens excluded.
TokenSpans = Callable[[str], list[tuple[int, int]]]

SECTION_STRATEGY = "section"
SECTION_MIN_STRATEGY = "section_min"
FIXED_STRATEGY = "fixed"
FIXED_TITLED_STRATEGY = "fixed_titled"
SECTION_MIN_TOKENS = 64
FIXED_WINDOW_TOKENS = 256
FIXED_OVERLAP_TOKENS = 40

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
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


def _split_blocks(lines: list[str]) -> list[str]:
    """Group section lines into units: paragraphs (and table-row sentences) split by blank lines."""
    units: list[str] = []
    buf: list[str] = []

    def flush_buf() -> None:
        """Close the current paragraph."""
        if buf:
            text = "\n".join(buf).strip()
            if text:
                units.append(text)
            buf.clear()

    for line in lines:
        if not line.strip():
            flush_buf()
        else:
            buf.append(line.rstrip())
    flush_buf()
    return units


def parse_markdown_sections(title: str, body: str) -> list[_Section]:
    """Split a normalised markdown body into sections keyed by heading path."""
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
        level, heading = len(match.group(1)), match.group(2).strip()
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


def chunk_section(
    doc: Document, count_tokens: TokenCounter, max_tokens: int, token_spans: TokenSpans | None = None
) -> list[Chunk]:
    """`section` strategy on a normalised document."""
    if doc.doc_type == "pdf":
        return chunk_pdf_pages(doc.title, doc.pages, count_tokens, max_tokens)
    return chunk_markdown(doc.title, doc.body, count_tokens, max_tokens)


def _merge_two(first: Chunk, second: Chunk, count_tokens: TokenCounter) -> Chunk:
    """One chunk made of two neighbours; each part keeps its own contextual header."""
    text = first.text + "\n\n" + second.text
    paths = [p for p in dict.fromkeys([first.heading_path, second.heading_path]) if p]
    meta: dict = {"has_price": bool(first.metadata.get("has_price") or second.metadata.get("has_price")),
                  "merged": first.metadata.get("merged", 1) + second.metadata.get("merged", 1)}
    pages = sorted({p for c in (first, second) for p in c.metadata.get("pages", [c.metadata.get("page")])
                    if p is not None})
    if pages:
        meta["page"] = pages[0]
        meta["pages"] = pages
    return Chunk(chunk_index=first.chunk_index, heading_path=" + ".join(paths), text=text,
                 token_count=count_tokens(text), metadata=meta)


def merge_small_chunks(
    chunks: list[Chunk], count_tokens: TokenCounter, max_tokens: int, min_tokens: int = SECTION_MIN_TOKENS
) -> list[Chunk]:
    """Merge every chunk under min_tokens into the next one (backward if last or if forward
    would exceed max_tokens); a merge that is still small keeps merging forward. Renumbers."""
    out: list[Chunk] = []
    pending: Chunk | None = None
    for chunk in chunks:
        if pending is not None:
            merged = _merge_two(pending, chunk, count_tokens)
            if merged.token_count <= max_tokens:
                chunk = merged
            elif out and (back := _merge_two(out[-1], pending, count_tokens)).token_count <= max_tokens:
                out[-1] = back
            else:
                out.append(pending)  # neither neighbour has room: stays small
            pending = None
        if chunk.token_count < min_tokens:
            pending = chunk
        else:
            out.append(chunk)
    if pending is not None:
        if out and (back := _merge_two(out[-1], pending, count_tokens)).token_count <= max_tokens:
            out[-1] = back
        else:
            out.append(pending)
    return [replace(c, chunk_index=i) for i, c in enumerate(out)]


def chunk_section_min(
    doc: Document, count_tokens: TokenCounter, max_tokens: int, token_spans: TokenSpans | None = None
) -> list[Chunk]:
    """`section_min` strategy: section chunks with sub-minimum chunks merged into a neighbour."""
    return merge_small_chunks(chunk_section(doc, count_tokens, max_tokens), count_tokens, max_tokens)


def fixed_windows(
    text: str,
    prefix: str,
    count_tokens: TokenCounter,
    token_spans: TokenSpans,
    window: int = FIXED_WINDOW_TOKENS,
    overlap: int = FIXED_OVERLAP_TOKENS,
) -> list[tuple[int, int]]:
    """Char (start, end) of each fixed window over `text`; prefix + window <= `window` tokens.

    The budget per window is `window` minus the tokens of the prefix alone (which include the
    model's [CLS]/[SEP]). Ends and the next start are moved back to a word start (a token
    preceded by whitespace), so words are not cut; consecutive windows share >= `overlap`
    tokens unless a single word is longer than the budget.
    """
    spans = token_spans(text)
    n = len(spans)
    if n == 0:
        return []
    budget = window - count_tokens(prefix)
    if budget <= overlap:
        raise ValueError(f"prefix {prefix!r} leaves {budget} tokens, not more than the overlap {overlap}")
    word_start = [i == 0 or spans[i][0] > spans[i - 1][1] for i in range(n)]

    def back_to_word_start(i: int, floor: int) -> int:
        """Largest j in (floor, i] that starts a word, or i if there is none."""
        j = i
        while j > floor and not word_start[j]:
            j -= 1
        return j if j > floor else i

    out: list[tuple[int, int]] = []
    start = 0
    while True:
        end = min(start + budget, n)
        if end < n:
            end = back_to_word_start(end, start)
        while end - start > 1 and count_tokens(prefix + text[spans[start][0]:spans[end - 1][1]]) > window:
            end -= 1  # safety net: tokenising the slice gave more tokens than slicing the tokens
        out.append((spans[start][0], spans[end - 1][1]))
        if end >= n:
            return out
        nxt = back_to_word_start(max(end - overlap, start + 1), start)
        start = nxt if nxt > start else end


def _fixed_chunks(doc: Document, count_tokens: TokenCounter, token_spans: TokenSpans | None,
                  titled: bool) -> list[Chunk]:
    """Fixed windows over the normalised running text, with or without the title prefix."""
    if token_spans is None:
        raise ValueError("fixed strategies need token_spans")
    plain = plain_text(doc)
    prefix = f"{doc.title}: " if titled else ""
    chunks = []
    for i, (a, b) in enumerate(fixed_windows(plain.text, prefix, count_tokens, token_spans)):
        body = plain.text[a:b]
        text = prefix + body
        meta: dict = {"has_price": has_price(body), "char_span": [a, b]}
        page = plain.page_at(a)
        if page is not None:
            meta["page"] = page
        chunks.append(Chunk(chunk_index=i, heading_path="", text=text,
                            token_count=count_tokens(text), metadata=meta))
    return chunks


def chunk_fixed(
    doc: Document, count_tokens: TokenCounter, max_tokens: int, token_spans: TokenSpans | None = None
) -> list[Chunk]:
    """`fixed` strategy: 256-token windows, 40 overlap, no header (max_tokens is not used)."""
    return _fixed_chunks(doc, count_tokens, token_spans, titled=False)


def chunk_fixed_titled(
    doc: Document, count_tokens: TokenCounter, max_tokens: int, token_spans: TokenSpans | None = None
) -> list[Chunk]:
    """`fixed_titled` strategy: `fixed` with a "<doc title>: " prefix counted in the window."""
    return _fixed_chunks(doc, count_tokens, token_spans, titled=True)


StrategyFn = Callable[[Document, TokenCounter, int, TokenSpans | None], list[Chunk]]
STRATEGIES: dict[str, StrategyFn] = {
    SECTION_STRATEGY: chunk_section,
    SECTION_MIN_STRATEGY: chunk_section_min,
    FIXED_STRATEGY: chunk_fixed,
    FIXED_TITLED_STRATEGY: chunk_fixed_titled,
}


def chunk_document(
    doc: Document,
    count_tokens: TokenCounter,
    max_tokens: int,
    strategy: str = SECTION_STRATEGY,
    token_spans: TokenSpans | None = None,
) -> list[Chunk]:
    """Normalise a loaded Document, then chunk it with the named strategy."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown chunking strategy '{strategy}' (known: {sorted(STRATEGIES)})")
    return STRATEGIES[strategy](normalise_document(doc), count_tokens, max_tokens, token_spans)
