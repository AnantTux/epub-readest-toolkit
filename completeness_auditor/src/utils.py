"""
EPUB Completeness Auditor - Shared Utilities & Data Structures.
"""

import os
import re
import hashlib
import logging
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Union
import lxml.html


class Severity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class IssueCategory(str, Enum):
    CHAPTER = "CHAPTER"
    TEXT = "TEXT"
    IMAGE = "IMAGE"
    STRUCTURE = "STRUCTURE"
    ENDING = "ENDING"
    METADATA = "METADATA"


class CompletenessClassification(str, Enum):
    LIKELY_COMPLETE = "LIKELY COMPLETE"
    POSSIBLY_INCOMPLETE = "POSSIBLY INCOMPLETE"
    LIKELY_INCOMPLETE = "LIKELY INCOMPLETE"
    UNDETERMINED = "UNDETERMINED"


@dataclass
class AuditIssue:
    category: IssueCategory
    severity: Severity
    confidence: float
    description: str
    file_path: Optional[str] = None
    location_or_section: Optional[str] = None
    evidence: Optional[str] = None
    excerpt: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category.value,
            "severity": self.severity.value,
            "confidence": round(self.confidence, 2),
            "description": self.description,
            "file_path": self.file_path,
            "location_or_section": self.location_or_section,
            "evidence": self.evidence,
            "excerpt": self.excerpt,
        }


def calculate_sha256(file_path: str) -> str:
    """Computes SHA-256 hash of a file in binary mode."""
    if not os.path.isfile(file_path):
        raise FileNotFoundError(f"File not found for hashing: {file_path}")
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256_unmodified(file_path: str, expected_hash: str) -> bool:
    """Verifies that the file on disk matches the expected SHA-256 hash."""
    current_hash = calculate_sha256(file_path)
    return current_hash == expected_hash


def is_safe_path(base_dir: str, path: str) -> bool:
    """Guards against directory traversal (Zip Slip)."""
    base_dir = os.path.abspath(base_dir)
    target_path = os.path.abspath(path)
    return os.path.commonpath([base_dir]) == os.path.commonpath([base_dir, target_path])


def get_logger(name: str = "CompletenessAuditor", verbose: bool = False) -> logging.Logger:
    """Configures a standard logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        fmt = logging.Formatter("[%(levelname)s] %(asctime)s - %(message)s", datefmt="%H:%M:%S")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    return logger


def parse_html_tree(html_text_or_bytes: Union[str, bytes]) -> lxml.html.HtmlElement:
    """Safely parses HTML/XHTML content into an lxml element tree with UTF-8 encoding."""
    parser = lxml.html.HTMLParser(encoding="utf-8")
    if isinstance(html_text_or_bytes, str):
        cleaned = re.sub(r"^\s*<\?xml[^>]*\?>", "", html_text_or_bytes, flags=re.IGNORECASE)
        cleaned = cleaned.replace("\x00", "")
        data = cleaned.encode("utf-8", errors="ignore")
    elif isinstance(html_text_or_bytes, bytes):
        cleaned = re.sub(rb"^\s*<\?xml[^>]*\?>", b"", html_text_or_bytes, flags=re.IGNORECASE)
        cleaned = cleaned.replace(b"\x00", b"")
        data = cleaned
    else:
        return lxml.html.Element("html")
    try:
        return lxml.html.fromstring(data, parser=parser)
    except Exception:
        return lxml.html.Element("html")
