"""Generate the corpus PDFs from their markdown sources (dev tool; needs reportlab).

    cd backend && PYTHONPATH=. .venv/bin/python scripts/make_corpus_pdfs.py

Source format (knowledge/pdf_sources/*.md): YAML frontmatter with title, topic, authority
(clinic | third_party, required), effective_date, output (PDF file name in knowledge/corpus/); body uses "## " headings,
blank-line paragraphs, "- " bullets and a "<<<pagebreak>>>" line for a forced page break.

Output is byte-for-byte reproducible (reportlab invariant mode), so regenerating an
unchanged source does not change the file hash and does not trigger a re-ingest.
"""
import logging
import re
import sys
from pathlib import Path

import yaml
from reportlab import rl_config
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer
from reportlab.platypus.flowables import Flowable

logger = logging.getLogger(__name__)

BACKEND = Path(__file__).resolve().parent.parent
SOURCES = BACKEND / "knowledge" / "pdf_sources"
CORPUS = BACKEND / "knowledge" / "corpus"
PAGE_BREAK = "<<<pagebreak>>>"


def _escape(text: str) -> str:
    """Escape characters that reportlab's paragraph markup treats specially."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def parse_source(text: str) -> tuple[dict, str]:
    """Split a source file into its frontmatter dict and body."""
    match = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        raise ValueError("PDF source needs YAML frontmatter")
    return yaml.safe_load(match.group(1)), text[match.end():]


def body_to_flowables(body: str) -> list[Flowable]:
    """Turn the simple markdown body into reportlab flowables."""
    styles = getSampleStyleSheet()
    story: list[Flowable] = []
    for block in re.split(r"\n\s*\n", body.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if lines[0] == PAGE_BREAK:
            story.append(PageBreak())
        elif lines[0].startswith("## "):
            story.append(Paragraph(_escape(lines[0][3:]), styles["Heading2"]))
        elif all(ln.startswith("- ") for ln in lines):
            items = [ListItem(Paragraph(_escape(ln[2:]), styles["BodyText"])) for ln in lines]
            story.append(ListFlowable(items, bulletType="bullet"))
        else:
            story.append(Paragraph(_escape(" ".join(lines)), styles["BodyText"]))
            story.append(Spacer(1, 4))
    return story


def build_pdf(meta: dict, body: str, out_path: Path) -> None:
    """Write one PDF with a text layer and title/topic/date metadata in its info dict."""
    rl_config.invariant = 1  # fixed timestamps and IDs -> reproducible bytes
    if not meta.get("authority"):
        raise ValueError(f"{meta.get('title')}: PDF source needs 'authority' (clinic | third_party)")
    keywords = f"topic={meta['topic']}; authority={meta['authority']}; effective_date={meta['effective_date']}"
    if meta.get("supersedes"):
        keywords += f"; supersedes={meta['supersedes']}"
    doc = SimpleDocTemplate(
        str(out_path), pagesize=LETTER, title=meta["title"], keywords=keywords,
        author="Maple Grove Family Clinic", topMargin=inch, bottomMargin=inch,
    )
    styles = getSampleStyleSheet()
    doc.build([Paragraph(_escape(meta["title"]), styles["Title"]), *body_to_flowables(body)])


def main() -> int:
    """Build every PDF source into the corpus folder."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sources = sorted(SOURCES.glob("*.md"))
    for src in sources:
        meta, body = parse_source(src.read_text(encoding="utf-8"))
        out = CORPUS / meta["output"]
        build_pdf(meta, body, out)
        logger.info("wrote %s", out.relative_to(BACKEND))
    return 0 if sources else 1


if __name__ == "__main__":
    sys.exit(main())
