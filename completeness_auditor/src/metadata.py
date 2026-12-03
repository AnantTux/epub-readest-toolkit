"""
Book Metadata Inspector.
Extracts Dublin Core and EPUB3 package metadata, validates essential fields,
and captures cryptographic file attributes.
"""

import os
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List
from lxml import etree

from .utils import AuditIssue, Severity, IssueCategory, calculate_sha256
from .extractor import EpubPackage


@dataclass
class BookMetadata:
    title: str = "Unknown Title"
    author: str = "Unknown Author"
    publisher: Optional[str] = None
    isbn: Optional[str] = None
    identifier: Optional[str] = None
    language: str = "en"
    published_date: Optional[str] = None
    description: Optional[str] = None
    file_size_bytes: int = 0
    sha256: str = ""
    total_manifest_items: int = 0
    total_spine_items: int = 0
    total_images: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "author": self.author,
            "publisher": self.publisher,
            "isbn": self.isbn,
            "identifier": self.identifier,
            "language": self.language,
            "published_date": self.published_date,
            "description": (self.description[:150] + "...") if self.description and len(self.description) > 150 else self.description,
            "file_size_bytes": self.file_size_bytes,
            "sha256": self.sha256,
            "total_manifest_items": self.total_manifest_items,
            "total_spine_items": self.total_spine_items,
            "total_images": self.total_images,
        }


class MetadataInspector:
    """Extracts and validates EPUB metadata."""

    @staticmethod
    def inspect(pkg: EpubPackage) -> tuple[BookMetadata, List[AuditIssue]]:
        issues: List[AuditIssue] = []
        meta = BookMetadata()

        # Physical file attributes
        meta.file_size_bytes = os.path.getsize(pkg.epub_path)
        meta.sha256 = pkg.initial_sha256
        meta.total_manifest_items = len(pkg.manifest)
        meta.total_spine_items = len(pkg.spine)
        meta.total_images = sum(1 for item in pkg.manifest.values() if item.media_type.startswith("image/"))

        # Parse XML metadata if present
        if pkg.metadata_xml is not None:
            # Title
            title_el = pkg.metadata_xml.xpath(".//*[local-name()='title']")
            if title_el and title_el[0].text:
                meta.title = title_el[0].text.strip()
            else:
                issues.append(AuditIssue(
                    category=IssueCategory.METADATA,
                    severity=Severity.LOW,
                    confidence=0.90,
                    description="EPUB package is missing a declared Dublin Core title.",
                    evidence="No <dc:title> element found in OPF metadata."
                ))

            # Creator / Author
            creator_el = pkg.metadata_xml.xpath(".//*[local-name()='creator']")
            if creator_el and creator_el[0].text:
                meta.author = creator_el[0].text.strip()
            else:
                issues.append(AuditIssue(
                    category=IssueCategory.METADATA,
                    severity=Severity.LOW,
                    confidence=0.85,
                    description="EPUB package is missing a declared author/creator.",
                    evidence="No <dc:creator> element found in OPF metadata."
                ))

            # Publisher
            pub_el = pkg.metadata_xml.xpath(".//*[local-name()='publisher']")
            if pub_el and pub_el[0].text:
                meta.publisher = pub_el[0].text.strip()

            # Language
            lang_el = pkg.metadata_xml.xpath(".//*[local-name()='language']")
            if lang_el and lang_el[0].text:
                meta.language = lang_el[0].text.strip()

            # Date
            date_el = pkg.metadata_xml.xpath(".//*[local-name()='date']")
            if date_el and date_el[0].text:
                meta.published_date = date_el[0].text.strip()

            # Description
            desc_el = pkg.metadata_xml.xpath(".//*[local-name()='description']")
            if desc_el and desc_el[0].text:
                meta.description = desc_el[0].text.strip()

            # Identifiers & ISBN
            ident_els = pkg.metadata_xml.xpath(".//*[local-name()='identifier']")
            for el in ident_els:
                val = el.text.strip() if el.text else ""
                scheme = el.get("{http://www.idpf.org/2007/opf}scheme") or el.get("scheme", "")
                if "isbn" in scheme.lower() or "isbn" in val.lower():
                    meta.isbn = val.replace("urn:isbn:", "").strip()
                if not meta.identifier:
                    meta.identifier = val

        return meta, issues
