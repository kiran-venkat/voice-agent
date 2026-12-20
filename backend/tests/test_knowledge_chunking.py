"""Unit tests for knowledge.chunking and knowledge.loaders (no database)."""
from pathlib import Path

import pytest

from knowledge.chunking import (
    chunk_document,
    chunk_markdown,
    has_price,
    prefix_for,
    split_sentences,
)
from knowledge.loaders import Document, load_document, parse_markdown
from knowledge.normalise import normalise_markdown, table_to_sentences


def md_doc(title: str, body: str) -> Document:
    """A markdown Document for chunker tests (hash and topic are placeholders)."""
    return Document(source_path="t.md", title=title, topic="general", doc_type="md",
                    content_hash="x", body=body)


def words(text: str) -> int:
    """Whitespace token counter: deterministic and model-free for unit tests."""
    return len(text.split())


def test_heading_split_builds_heading_paths() -> None:
    """Each heading starts a section; nested headings join with ' > '."""
    body = "Intro line.\n\n## Fees\n\nFees text.\n\n### Physio\n\nPhysio text.\n\n## Hours\n\nOpen daily.\n"
    chunks = chunk_markdown("Doc", body, words, 100)
    assert [c.heading_path for c in chunks] == ["", "Fees", "Fees > Physio", "Hours"]
    assert chunks[2].text == "Doc > Fees > Physio: Physio text."
    assert [c.chunk_index for c in chunks] == [0, 1, 2, 3]


def test_leading_title_heading_is_not_repeated() -> None:
    """A '# <title>' heading would duplicate the prefix, so it is dropped from the path."""
    chunks = chunk_markdown("Doc", "# Doc\n\n## Part\n\nText.\n", words, 50)
    assert chunks[0].heading_path == "Part"
    assert chunks[0].text.startswith("Doc > Part: ")


def test_long_section_splits_on_paragraph_boundaries() -> None:
    """A section over the cap is split between paragraphs; every paragraph stays whole."""
    paragraphs = [f"Paragraph {i} " + " ".join(["word"] * 12) + "." for i in range(6)]
    body = "## Long\n\n" + "\n\n".join(paragraphs) + "\n"
    chunks = chunk_markdown("Doc", body, words, 40)
    assert len(chunks) > 1
    for p in paragraphs:
        assert sum(p in c.text for c in chunks) == 1, "paragraph split or duplicated"
    assert all(c.heading_path == "Long" for c in chunks)


def test_oversized_paragraph_splits_on_sentences_not_mid_sentence() -> None:
    """A single paragraph over the cap is split at sentence ends only."""
    sentences = [f"Sentence number {i} has exactly eight words." for i in range(10)]
    body = "## One\n\n" + " ".join(sentences) + "\n"
    chunks = chunk_markdown("Doc", body, words, 30)
    assert len(chunks) > 1
    for c in chunks:
        assert c.text.endswith(".")
    joined = " ".join(c.text.split(": ", 1)[1].replace("\n\n", " ") for c in chunks)
    assert joined == " ".join(sentences)


def test_table_rows_become_sentences_with_headers() -> None:
    """Each data row becomes one sentence that repeats every column header."""
    table = [
        "| Service | New patient | Returning patient |",
        "|---|:---:|---|",
        "| Physio initial assessment | $160 | $140 |",
        "| Physio follow-up | $115 | — |",
    ]
    assert table_to_sentences(table) == [
        "Service: Physio initial assessment; New patient: $160; Returning patient: $140.",
        "Service: Physio follow-up; New patient: $115.",
    ]


def test_table_split_across_chunks_keeps_headers() -> None:
    """With a tiny cap each row lands in its own chunk and still carries the headers."""
    rows = "\n".join(f"| Item {i} | ${i}0 |" for i in range(8))
    body = f"## Fees\n\nIntro paragraph.\n\n| Service | Price |\n|---|---|\n{rows}\n"
    chunks = chunk_document(md_doc("Doc", body), words, 12)
    row_chunks = [c for c in chunks if "Item" in c.text]
    assert len(row_chunks) >= 2
    for c in row_chunks:
        for line in c.text.split(": ", 1)[1].split("\n\n"):
            if "Item" in line:
                assert line.startswith("Service: Item") and "; Price: $" in line


def test_every_chunk_has_title_and_heading_prefix() -> None:
    """Chunk text starts with '<title> > <heading path>: ' (or '<title>: ' with no heading)."""
    body = "Top text.\n\n## A\n\nAlpha.\n\n## B\n\n### C\n\nCharlie.\n"
    for c in chunk_markdown("Clinic Doc", body, words, 100):
        assert c.text.startswith(prefix_for("Clinic Doc", c.heading_path))
    assert prefix_for("T", "") == "T: "


def test_token_cap_and_counts() -> None:
    """No chunk exceeds the cap, and token_count is the count of the full prefixed text."""
    body = "## S\n\n" + "\n\n".join(" ".join(["w"] * n) + "." for n in (5, 9, 14, 3, 20, 7)) + "\n"
    chunks = chunk_markdown("Doc", body, words, 25)
    assert all(c.token_count <= 25 for c in chunks)
    assert all(c.token_count == words(c.text) for c in chunks)


def test_has_price_flag() -> None:
    """has_price is set for currency amounts, not for phone numbers or plain numbers."""
    assert has_price("Follow-up session: $95.")
    assert has_price("The fee is 40 dollars.")
    assert has_price("$1,200.00 total")
    assert not has_price("Call 555-0142 between 9 and 5.")
    assert not has_price("Fast for 10 to 12 hours.")
    chunks = chunk_markdown("Doc", "## A\n\nCosts $35.\n\n## B\n\nNo money here.\n", words, 50)
    assert normalise_markdown("## A\n\nCosts $35.\n") == "## A\n\nCosts $35.\n"
    assert [c.metadata["has_price"] for c in chunks] == [True, False]


def test_sentence_splitter_keeps_decimals_and_times() -> None:
    """'$0.25' and '8:00 a.m.' do not cause false sentence breaks before lower-case words."""
    text = "Copies cost $0.25 per page. We open at 8:00 a.m. on weekdays. Call us."
    assert split_sentences(text) == ["Copies cost $0.25 per page.", "We open at 8:00 a.m. on weekdays.", "Call us."]


def test_frontmatter_parsing_and_topic_validation() -> None:
    """Frontmatter fields load; an unknown topic is rejected."""
    raw = (b"---\ntitle: T\ntopic: pricing\nauthority: clinic\neffective_date: 2027-01-01\nsupersedes: old/t.md\n"
           b"---\n## H\n\nx\n")
    doc = parse_markdown(raw, "t.md")
    assert (doc.title, doc.topic, str(doc.effective_date), doc.supersedes) == ("T", "pricing", "2027-01-01", "old/t.md")
    assert doc.authority == "clinic"
    with pytest.raises(ValueError, match="topic"):
        parse_markdown(raw.replace(b"pricing", b"prices"), "t.md")


def test_pdf_chunks_carry_page_numbers(tmp_path: Path) -> None:
    """A tiny generated two-page PDF yields chunks with page metadata and detected headings."""
    from scripts.make_corpus_pdfs import build_pdf

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    body = (
        "## First topic\n\nThe first page talks about parking. It costs $5 per day.\n\n"
        "<<<pagebreak>>>\n\n## Second topic\n\nThe second page talks about bicycles and racks.\n"
    )
    meta = {"title": "Tiny Handbook", "topic": "general", "authority": "third_party",
            "effective_date": "2027-01-01"}
    build_pdf(meta, body, corpus / "tiny.pdf")

    doc = load_document(corpus / "tiny.pdf", corpus)
    assert doc.authority == "third_party"  # carried in /Keywords
    assert (doc.doc_type, doc.title, doc.topic, str(doc.effective_date)) == ("pdf", "Tiny Handbook", "general", "2027-01-01")
    assert len(doc.pages) == 2

    chunks = chunk_document(doc, words, 100)
    assert [c.metadata["page"] for c in chunks] == [1, 2]
    assert [c.heading_path for c in chunks] == ["Page 1 > First topic", "Page 2 > Second topic"]
    assert chunks[0].metadata["has_price"] and not chunks[1].metadata["has_price"]
    assert "parking" in chunks[0].text and "bicycles" in chunks[1].text


@pytest.mark.parametrize("strategy,cap", [("section", 350), ("section_min", 350),
                                          ("fixed", 256), ("fixed_titled", 256)])
def test_real_corpus_respects_model_token_cap(strategy: str, cap: int) -> None:
    """With the embedding model's tokenizer, no chunk of the real corpus exceeds its cap."""
    from config import settings
    from knowledge import embeddings
    from knowledge.loaders import list_corpus_files

    assert settings.chunk_max_tokens == 350
    root = Path(__file__).resolve().parent.parent / "knowledge" / "corpus"
    chunks = [
        c
        for p in list_corpus_files(root)
        for c in chunk_document(load_document(p, root), embeddings.count_tokens, settings.chunk_max_tokens,
                                strategy, embeddings.token_spans)
    ]
    assert chunks
    assert max(c.token_count for c in chunks) <= cap
    assert all(c.token_count == embeddings.count_tokens(c.text) for c in chunks)


def test_authority_is_required_and_validated(tmp_path: Path) -> None:
    """Hard problem 7: a markdown doc or PDF without authority, or with an unknown one, is an error."""
    from scripts.make_corpus_pdfs import build_pdf

    base = b"---\ntitle: T\ntopic: pricing\n---\nx\n"
    with pytest.raises(ValueError, match="authority"):
        parse_markdown(base, "t.md")
    with pytest.raises(ValueError, match="authority"):
        parse_markdown(base.replace(b"pricing\n", b"pricing\nauthority: vendor\n"), "t.md")
    assert parse_markdown(base.replace(b"pricing\n", b"pricing\nauthority: third_party\n"),
                          "t.md").authority == "third_party"
    with pytest.raises(ValueError, match="authority"):  # the generator refuses a source without it
        build_pdf({"title": "X", "topic": "general", "effective_date": "2027-01-01"}, "x", tmp_path / "x.pdf")


def test_every_corpus_document_declares_authority() -> None:
    """All 17 corpus documents load; only the partner-lab brochure is third_party."""
    from knowledge.ingest import DEFAULT_CORPUS
    from knowledge.loaders import list_corpus_files

    docs = [load_document(p, DEFAULT_CORPUS) for p in list_corpus_files(DEFAULT_CORPUS)]
    assert len(docs) == 17
    assert {d.source_path for d in docs if d.authority == "third_party"} == {"partner-lab-brochure.pdf"}
    assert all(d.authority in ("clinic", "third_party") for d in docs)
