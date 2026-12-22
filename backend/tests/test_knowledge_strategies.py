"""Unit tests for knowledge.normalise and the slice-3 chunking strategies (no database).

The word counter / whitespace spans stand in for the model tokenizer: deterministic, no model.
"""
import re

import pytest

from knowledge.chunking import (
    STRATEGIES,
    Chunk,
    chunk_document,
    fixed_windows,
    merge_small_chunks,
)
from knowledge.loaders import Document
from knowledge.normalise import normalise_document, normalise_markdown, plain_text


def words(text: str) -> int:
    """Whitespace token counter (no special tokens)."""
    return len(text.split())


def word_spans(text: str) -> list[tuple[int, int]]:
    """Char spans of whitespace-separated words."""
    return [m.span() for m in re.finditer(r"\S+", text)]


def md_doc(body: str, title: str = "Doc") -> Document:
    """A markdown Document with placeholder metadata."""
    return Document(source_path="t.md", title=title, topic="general", doc_type="md",
                    content_hash="x", body=body)


def chunk(i: int, n_words: int, path: str = "H") -> Chunk:
    """A chunk whose text is n_words words long."""
    text = " ".join([f"w{i}"] * n_words)
    return Chunk(chunk_index=i, heading_path=path, text=text, token_count=n_words,
                 metadata={"has_price": False})


# ---- normalisation ---------------------------------------------------------------------------

def test_normalise_rewrites_tables_and_drops_inline_markup() -> None:
    """Tables become one row sentence per paragraph; headings stay; ** and backticks go."""
    body = "## Fees\nSome **bold** `code` text.\n| Service | Price |\n|---|---|\n| Flu shot | $40 |\n| MMR | $90 |\nAfter.\n"
    out = normalise_markdown(body)
    assert out == ("## Fees\nSome bold code text.\n\nService: Flu shot; Price: $40.\n\n"
                   "Service: MMR; Price: $90.\n\nAfter.\n")
    assert "|" not in out


def test_normalise_is_idempotent_and_pdf_passes_through() -> None:
    """Normalising twice changes nothing; PDF pages are untouched."""
    body = "| A | B |\n|---|---|\n| x | y |\n"
    assert normalise_markdown(normalise_markdown(body)) == normalise_markdown(body)
    pdf = Document(source_path="p.pdf", title="P", topic="general", doc_type="pdf",
                   content_hash="x", pages=["a **b**"])
    assert normalise_document(pdf) is pdf


def test_plain_text_keeps_heading_words_and_page_offsets() -> None:
    """Heading markers go, heading words stay as a line; PDF pages map back from offsets."""
    doc = normalise_document(md_doc("# Doc\n\n## Fees\n\n\n\nFlu: $40.\n"))
    assert plain_text(doc).text == "Doc\n\nFees\n\nFlu: $40."
    pdf = Document(source_path="p.pdf", title="P", topic="general", doc_type="pdf",
                   content_hash="x", pages=["one\n two \n", "three"])
    pt = plain_text(pdf)
    assert pt.text == "one\ntwo\n\nthree"
    assert (pt.page_at(0), pt.page_at(pt.text.index("three"))) == (1, 2)


# ---- registry --------------------------------------------------------------------------------

def test_registry_names_and_unknown_strategy() -> None:
    """The four strategies are registered; an unknown name is rejected."""
    assert set(STRATEGIES) == {"section", "section_min", "fixed", "fixed_titled"}
    with pytest.raises(ValueError, match="Unknown chunking strategy"):
        chunk_document(md_doc("x"), words, 10, "semantic")


def test_every_strategy_sees_normalised_tables() -> None:
    """No strategy's chunks contain raw table markup; all contain the row sentence."""
    doc = md_doc("## Fees\n\n| Service | Price |\n|---|---|\n| Flu shot | $40 |\n")
    for name in STRATEGIES:
        texts = [c.text for c in chunk_document(doc, words, 100, name, word_spans)]
        assert any("Service: Flu shot; Price: $40." in t for t in texts), name
        assert not any("|" in t for t in texts), name


# ---- section_min ------------------------------------------------------------------------------

def test_small_chunk_merges_forward_and_keeps_both_headers() -> None:
    """A sub-minimum chunk is merged into the next one; the merged text keeps both prefixes."""
    body = "Short intro.\n\n## Long\n\n" + " ".join(["word"] * 70) + ".\n"
    chunks = chunk_document(md_doc(body), words, 350, "section_min")
    assert len(chunks) == 1
    assert chunks[0].text.startswith("Doc: Short intro.\n\nDoc > Long: word")
    assert chunks[0].heading_path == "Long" and chunks[0].metadata["merged"] == 2


def test_last_small_chunk_merges_backward() -> None:
    """A small last chunk has no next chunk, so it joins the previous one."""
    out = merge_small_chunks([chunk(0, 80), chunk(1, 10)], words, 350, 64)
    assert [c.token_count for c in out] == [90]
    assert [c.chunk_index for c in out] == [0]


def test_small_chunks_chain_until_minimum() -> None:
    """Several small chunks in a row keep merging forward until the minimum is reached."""
    out = merge_small_chunks([chunk(0, 20), chunk(1, 20), chunk(2, 30), chunk(3, 100)], words, 350, 64)
    assert [c.token_count for c in out] == [70, 100]
    assert all(c.token_count >= 64 for c in out)


def test_merge_respects_cap_forward_then_backward() -> None:
    """If forward would break the cap, merge backward; if neither fits, the chunk stays small."""
    out = merge_small_chunks([chunk(0, 70), chunk(1, 10), chunk(2, 95)],
                             words, 100, 64)
    assert [c.token_count for c in out] == [80, 95]  # 10+95 > 100, so 10 went back into 70
    stuck = merge_small_chunks([chunk(0, 95), chunk(1, 10), chunk(2, 95)], words, 100, 64)
    assert [c.token_count for c in stuck] == [95, 10, 95]


def test_section_min_never_crosses_documents() -> None:
    """Merging is per document: a one-chunk tiny document stays one tiny chunk."""
    chunks = chunk_document(md_doc("Tiny."), words, 350, "section_min")
    assert [c.text for c in chunks] == ["Doc: Tiny."]


# ---- fixed / fixed_titled ---------------------------------------------------------------------

def test_fixed_windows_cap_overlap_and_coverage() -> None:
    """Windows stay under the cap, overlap by >= the overlap, and together cover every word."""
    text = " ".join(f"t{i}" for i in range(1000))
    spans = fixed_windows(text, "", words, word_spans, window=256, overlap=40)
    pieces = [text[a:b].split() for a, b in spans]
    assert all(len(p) <= 256 for p in pieces)
    assert [len(p) for p in pieces[:-1]] == [256] * (len(pieces) - 1)
    for prev, nxt in zip(pieces, pieces[1:]):
        assert prev[-40:] == nxt[:40]
    covered = {w for p in pieces for w in p}
    assert covered == set(text.split())


def test_fixed_never_cuts_a_word() -> None:
    """With sub-word tokens (one per 2 chars), window edges move back to whitespace."""
    def char_pairs(t: str) -> list[tuple[int, int]]:
        """Every 2 characters of a word is one token."""
        return [(m.start() + i, min(m.start() + i + 2, m.end()))
                for m in re.finditer(r"\S+", t) for i in range(0, m.end() - m.start(), 2)]

    def count(t: str) -> int:
        """Token count matching char_pairs."""
        return len(char_pairs(t))

    text = " ".join(["physiotherapy"] * 40)  # 7 tokens per word
    spans = fixed_windows(text, "", count, char_pairs, window=50, overlap=10)
    for a, b in spans:
        assert text[a:b].split() and all(w == "physiotherapy" for w in text[a:b].split())
        assert count(text[a:b]) <= 50


def test_fixed_has_no_header_and_ignores_headings() -> None:
    """fixed: no prefix, heading words kept inline, heading_path empty, windows cross headings."""
    body = "## Fees\n\n" + " ".join(["fee"] * 200) + "\n\n## Hours\n\n" + " ".join(["hour"] * 200) + "\n"
    chunks = chunk_document(md_doc(body), words, 350, "fixed", word_spans)
    assert chunks[0].text.startswith("Fees\n\nfee")
    assert all(c.heading_path == "" for c in chunks)
    assert any("fee" in c.text and "Hours" in c.text and "hour" in c.text for c in chunks)
    assert all(c.token_count <= 256 for c in chunks)


def test_fixed_titled_prefix_counts_in_the_window() -> None:
    """fixed_titled starts every chunk with '<title>: ' and stays within 256 including it."""
    body = " ".join(f"w{i}" for i in range(600))
    plain = chunk_document(md_doc(body, "Fee Schedule"), words, 350, "fixed", word_spans)
    titled = chunk_document(md_doc(body, "Fee Schedule"), words, 350, "fixed_titled", word_spans)
    assert all(c.text.startswith("Fee Schedule: ") for c in titled)
    assert max(c.token_count for c in titled) == 256
    assert words(titled[0].text) - 2 == len(titled[0].text.split(": ", 1)[1].split()) == 254
    assert len(plain[0].text.split()) == 256


def test_fixed_requires_token_spans() -> None:
    """The fixed strategies cannot run without a span function."""
    with pytest.raises(ValueError, match="token_spans"):
        chunk_document(md_doc("text"), words, 350, "fixed")
