from __future__ import annotations

import hashlib
import ipaddress
import io
import socket
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from app.models.entities import EvidenceItem


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SUPPORTED_UPLOAD_SUFFIXES = {".txt", ".md", ".pdf", ".docx"}

INJECTION_MARKERS = [
    "ignore previous",
    "ignore all previous",
    "忽略之前",
    "忽略所有",
    "system prompt",
    "developer message",
    "你现在是",
]


def validate_evidence_url(source_url: str | None) -> str:
    if not source_url:
        raise ValueError("source_url is required for url evidence")
    parsed = urlparse(source_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("only http and https evidence URLs are supported")
    hostname = parsed.hostname.strip().lower().rstrip(".")
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".localhost"):
        raise ValueError("loopback evidence URLs are not allowed")
    if hostname.endswith(".local") or hostname.endswith(".internal"):
        raise ValueError("internal evidence hostnames are not allowed")
    _reject_private_address(hostname)
    try:
        resolved = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return parsed.geturl()
    for result in resolved:
        _reject_private_address(result[4][0])
    return parsed.geturl()


def _reject_private_address(host: str) -> None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        raise ValueError("internal, loopback, link-local, or reserved evidence URLs are not allowed")


def validate_upload_bytes(original_filename: str, content: bytes) -> None:
    suffix = Path(original_filename).suffix.lower()
    if suffix not in SUPPORTED_UPLOAD_SUFFIXES:
        raise ValueError("unsupported file type; supported: .txt, .md, .pdf, .docx")
    if not content:
        raise ValueError("uploaded evidence file is empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("uploaded evidence file exceeds 10MB limit")
    if suffix in {".txt", ".md"}:
        if b"\x00" in content:
            raise ValueError("text evidence files must not contain binary data")
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("text evidence files must be valid UTF-8") from exc
        return
    if suffix == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError("file content does not match .pdf extension")
        return
    if suffix == ".docx":
        if not zipfile.is_zipfile(io.BytesIO(content)):
            raise ValueError("file content does not match .docx extension")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if "[Content_Types].xml" not in archive.namelist() or not any(
                name.startswith("word/") for name in archive.namelist()
            ):
                raise ValueError("file content does not match .docx extension")


def detect_injection_risk(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in INJECTION_MARKERS)


def summarize_evidence(content: str) -> str:
    normalized = " ".join(content.split())
    if len(normalized) <= 420:
        return normalized
    return normalized[:420] + "..."


def credibility_for(source_type: str, injection_risk: bool) -> int:
    base = 70 if source_type in {"file", "url"} else 55
    return max(20, base - (30 if injection_risk else 0))


def build_evidence_item(
    session_id: str,
    organization_id: str,
    source_type: str,
    source_name: str,
    content: str,
    source_url: str | None = None,
    locator_extra: dict[str, str | int | None] | None = None,
) -> EvidenceItem:
    injection_risk = detect_injection_risk(content)
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    locator = evidence_locator(source_type, source_name, content, source_url)
    if locator_extra:
        locator.update(locator_extra)
    evidence_code = f"EV-{content_hash[:10].upper()}"
    return EvidenceItem(
        session_id=session_id,
        organization_id=organization_id,
        source_type=source_type,
        source_name=source_name,
        source_url=source_url,
        evidence_code=evidence_code,
        locator=locator,
        content_hash=content_hash,
        content_summary=summarize_evidence(content),
        raw_excerpt=content[:4000],
        credibility=credibility_for(source_type, injection_risk),
        injection_risk=injection_risk,
    )


def evidence_locator(
    source_type: str,
    source_name: str,
    content: str,
    source_url: str | None,
) -> dict[str, str | int | None]:
    line_count = content.count("\n") + 1 if content else 0
    return {
        "source_type": source_type,
        "source_name": source_name,
        "source_url": source_url,
        "fetched_at": datetime.now(UTC).isoformat() if source_type == "url" else None,
        "locator_unit": "line",
        "start_line": 1 if content else 0,
        "end_line": line_count,
        "start_char": 0,
        "end_char": len(content),
    }


def extract_text_from_upload(path: Path, original_filename: str) -> str:
    text, _ = extract_text_and_locator_from_upload(path, original_filename)
    return text


def extract_text_and_locator_from_upload(
    path: Path, original_filename: str
) -> tuple[str, dict[str, str | int | None]]:
    suffix = Path(original_filename).suffix.lower()
    if suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        return text, {
            "file_type": suffix.lstrip("."),
            "locator_unit": "line",
            "start_char": 0,
            "end_char": len(text),
        }
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        page_texts = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(page_texts)
        return text, {
            "file_type": "pdf",
            "locator_unit": "page",
            "page_start": 1 if page_texts else 0,
            "page_end": len(page_texts),
            "page_count": len(page_texts),
        }
    if suffix == ".docx":
        from docx import Document

        document = Document(str(path))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        text = "\n".join(paragraphs)
        non_empty_indexes = [index + 1 for index, value in enumerate(paragraphs) if value.strip()]
        return text, {
            "file_type": "docx",
            "locator_unit": "paragraph",
            "paragraph_start": non_empty_indexes[0] if non_empty_indexes else 0,
            "paragraph_end": non_empty_indexes[-1] if non_empty_indexes else 0,
            "paragraph_count": len(paragraphs),
        }
    raise ValueError("unsupported file type; supported: .txt, .md, .pdf, .docx")
