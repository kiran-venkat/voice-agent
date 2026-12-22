"""Load corpus files (markdown with YAML frontmatter, or PDF) into Document objects.

Markdown frontmatter fields: title, topic, authority, effective_date, optional supersedes.
PDFs carry the same fields in their info dictionary: /Title, plus /Keywords of the
form "topic=pricing; authority=clinic; effective_date=2027-01-01; supersedes=archive/x.pdf".
`authority` (clinic | third_party) is REQUIRED (hard problem 7: clinic material wins over
third-party material such as a partner's brochure); a document without it is an error.
"""
import hashlib
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml
from pypdf import PdfReader

logger = logging.getLogger(__name__)

TOPICS = {"services", "pricing", "policies", "insurance", "prep", "general"}
AUTHORITIES = {"clinic", "third_party"}
SUPPORTED_SUFFIXES = {".md": "md", ".pdf": "pdf"}
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class Document:
    """A loaded corpus file: metadata plus its text (markdown body or PDF pages)."""

    source_path: str  # relative to the corpus root, POSIX separators
    title: str
    topic: str
    doc_type: str  # md | pdf
    content_hash: str  # sha256 of the raw file bytes
    effective_date: date | None = None
    supersedes: str | None = None
    body: str = ""  # markdown body without frontmatter ('' for pdf)
    pages: list[str] = field(default_factory=list)  # pdf text per page ([] for md)
    authority: str = "clinic"  # clinic | third_party; the loaders require it explicitly


def sha256_bytes(data: bytes) -> str:
    """Hex sha256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def list_corpus_files(root: Path) -> list[Path]:
    """All supported files under the corpus root, sorted for stable runs."""
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES)


def relative_source_path(path: Path, root: Path) -> str:
    """Path relative to the corpus root, with forward slashes."""
    return path.relative_to(root).as_posix()


def _parse_date(value: object) -> date | None:
    """Accept a YAML date or an ISO string; None when missing."""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def _check_topic(topic: str, source_path: str) -> str:
    """Reject unknown topics so typos don't silently create new categories."""
    if topic not in TOPICS:
        raise ValueError(f"{source_path}: topic '{topic}' is not one of {sorted(TOPICS)}")
    return topic


def _check_authority(value: object, source_path: str) -> str:
    """Require authority: clinic | third_party (no default: an undeclared source is an error)."""
    authority = str(value or "").strip()
    if not authority:
        raise ValueError(f"{source_path}: 'authority' is required (one of {sorted(AUTHORITIES)})")
    if authority not in AUTHORITIES:
        raise ValueError(f"{source_path}: authority '{authority}' is not one of {sorted(AUTHORITIES)}")
    return authority


def parse_markdown(raw: bytes, source_path: str) -> Document:
    """Parse a markdown file's bytes (frontmatter + body) into a Document."""
    text = raw.decode("utf-8")
    match = _FRONTMATTER.match(text)
    if not match:
        raise ValueError(f"{source_path}: missing YAML frontmatter")
    meta = yaml.safe_load(match.group(1)) or {}
    for required in ("title", "topic"):
        if not meta.get(required):
            raise ValueError(f"{source_path}: frontmatter field '{required}' is required")
    return Document(
        source_path=source_path,
        title=str(meta["title"]).strip(),
        topic=_check_topic(str(meta["topic"]).strip(), source_path),
        authority=_check_authority(meta.get("authority"), source_path),
        doc_type="md",
        content_hash=sha256_bytes(raw),
        effective_date=_parse_date(meta.get("effective_date")),
        supersedes=(str(meta["supersedes"]).strip() if meta.get("supersedes") else None),
        body=text[match.end():],
    )


def _parse_keywords(keywords: str) -> dict[str, str]:
    """Parse 'key=value; key=value' from a PDF /Keywords entry."""
    out: dict[str, str] = {}
    for part in keywords.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            out[key.strip()] = value.strip()
    return out


def parse_pdf(raw: bytes, source_path: str) -> Document:
    """Parse a PDF (text layer only, no OCR) into a Document with one string per page."""
    reader = PdfReader(io.BytesIO(raw))  # same bytes that were hashed
    info = reader.metadata or {}
    title = str(info.get("/Title") or Path(source_path).stem.replace("-", " ").title())
    kw = _parse_keywords(str(info.get("/Keywords") or ""))
    pages = [(page.extract_text() or "") for page in reader.pages]
    if not any(p.strip() for p in pages):
        logger.warning("%s: no text layer found (scanned PDF?)", source_path)
    return Document(
        source_path=source_path,
        title=title.strip(),
        topic=_check_topic(kw.get("topic", "general"), source_path),
        authority=_check_authority(kw.get("authority"), source_path),
        doc_type="pdf",
        content_hash=sha256_bytes(raw),
        effective_date=_parse_date(kw.get("effective_date")),
        supersedes=kw.get("supersedes") or None,
        pages=pages,
    )


def load_document(path: Path, root: Path) -> Document:
    """Read one corpus file from disk and parse it by extension (sync; call via to_thread)."""
    raw = path.read_bytes()
    source_path = relative_source_path(path, root)
    kind = SUPPORTED_SUFFIXES[path.suffix.lower()]
    if kind == "md":
        return parse_markdown(raw, source_path)
    return parse_pdf(raw, source_path)
