"""
Strict Read-Only EPUB Extraction Engine.
Extracts EPUB contents safely to ephemeral storage with path containment checks
and cryptographic invariance verification.
"""

import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from lxml import etree

from .utils import calculate_sha256, verify_sha256_unmodified, is_safe_path, get_logger

logger = get_logger("Extractor")


@dataclass
class ManifestItem:
    id: str
    href: str
    media_type: str
    properties: Optional[str] = None
    full_path: str = ""


@dataclass
class SpineItem:
    idref: str
    linear: str = "yes"
    href: str = ""
    full_path: str = ""


@dataclass
class EpubPackage:
    epub_path: str
    initial_sha256: str
    root_dir: str
    opf_rel_path: str
    opf_full_path: str
    opf_dir: str
    manifest: Dict[str, ManifestItem] = field(default_factory=dict)
    spine: List[SpineItem] = field(default_factory=list)
    metadata_xml: Optional[etree._Element] = None
    toc_item_id: Optional[str] = None
    toc_href: Optional[str] = None
    nav_href: Optional[str] = None

    def read_text(self, rel_path: str, encoding: str = "utf-8") -> str:
        """Reads a file relative to the OPF directory or root as text."""
        p = self.resolve_path(rel_path)
        with open(p, "r", encoding=encoding, errors="ignore") as f:
            return f.read()

    def read_bytes(self, rel_path: str) -> bytes:
        """Reads a file relative to the OPF directory or root as raw bytes."""
        p = self.resolve_path(rel_path)
        with open(p, "rb") as f:
            return f.read()

    def resolve_path(self, rel_path: str) -> str:
        """Resolves a relative path to full disk path inside root."""
        from urllib.parse import unquote
        clean_rel = unquote(rel_path)
        for cand in [rel_path, clean_rel]:
            p1 = os.path.normpath(os.path.join(self.opf_dir, cand))
            if os.path.exists(p1) and is_safe_path(self.root_dir, p1):
                return p1
            p2 = os.path.normpath(os.path.join(self.root_dir, cand))
            if os.path.exists(p2) and is_safe_path(self.root_dir, p2):
                return p2
        return os.path.normpath(os.path.join(self.opf_dir, clean_rel))

    def close(self):
        """Cleans up ephemeral temp storage and checks read-only invariant."""
        if os.path.exists(self.root_dir):
            shutil.rmtree(self.root_dir, ignore_errors=True)
        # Check read-only invariant
        if not verify_sha256_unmodified(self.epub_path, self.initial_sha256):
            raise RuntimeError(
                f"CRITICAL INTEGRITY FAILURE: Input EPUB was modified during inspection! "
                f"Original SHA-256: {self.initial_sha256}, New SHA-256: {calculate_sha256(self.epub_path)}"
            )

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class ReadOnlyExtractor:
    """Safely extracts an EPUB for inspection in read-only mode."""

    @staticmethod
    def extract(epub_path: str) -> EpubPackage:
        if not os.path.isfile(epub_path):
            raise FileNotFoundError(f"EPUB file not found: {epub_path}")

        initial_sha256 = calculate_sha256(epub_path)
        temp_dir = tempfile.mkdtemp(prefix="epub_audit_")

        try:
            with zipfile.ZipFile(epub_path, "r") as zf:
                for member in zf.infolist():
                    target_path = os.path.join(temp_dir, member.filename)
                    if not is_safe_path(temp_dir, target_path):
                        raise ValueError(f"Zip-slip security violation in EPUB: {member.filename}")
                    zf.extract(member, temp_dir)

            # Locate OPF from container.xml
            container_path = os.path.join(temp_dir, "META-INF", "container.xml")
            if not os.path.isfile(container_path):
                raise ValueError("Corrupt EPUB: Missing META-INF/container.xml")

            tree = etree.parse(container_path)
            rootfiles = tree.xpath("//*[local-name()='rootfile']")
            if not rootfiles:
                raise ValueError("Corrupt EPUB: No <rootfile> declared in container.xml")

            opf_rel = rootfiles[0].get("full-path")
            opf_full = os.path.normpath(os.path.join(temp_dir, opf_rel))
            if not os.path.isfile(opf_full):
                raise ValueError(f"Corrupt EPUB: Declared OPF not found: {opf_rel}")

            opf_dir = os.path.dirname(opf_full)

            # Parse OPF package document
            parser = etree.XMLParser(recover=True)
            opf_tree = etree.parse(opf_full, parser)

            manifest: Dict[str, ManifestItem] = {}
            spine: List[SpineItem] = []
            metadata_el = opf_tree.find("{*}metadata")
            spine_el = opf_tree.find("{*}spine")
            manifest_el = opf_tree.find("{*}manifest")

            toc_item_id = spine_el.get("toc") if spine_el is not None else None
            toc_href = None
            nav_href = None

            if manifest_el is not None:
                for item in manifest_el.findall("{*}item"):
                    i_id = item.get("id")
                    i_href = item.get("href")
                    i_type = item.get("media-type", "")
                    i_props = item.get("properties")
                    if i_id and i_href:
                        from urllib.parse import unquote
                        clean_href = unquote(i_href)
                        cand1 = os.path.normpath(os.path.join(opf_dir, clean_href))
                        cand2 = os.path.normpath(os.path.join(opf_dir, i_href))
                        full_p = cand1 if os.path.exists(cand1) else cand2
                        manifest[i_id] = ManifestItem(
                            id=i_id,
                            href=i_href,
                            media_type=i_type,
                            properties=i_props,
                            full_path=full_p
                        )
                        if i_id == toc_item_id:
                            toc_href = i_href
                        if i_props and "nav" in i_props.split():
                            nav_href = i_href

            if spine_el is not None:
                for itemref in spine_el.findall("{*}itemref"):
                    idref = itemref.get("idref")
                    linear = itemref.get("linear", "yes")
                    if idref in manifest:
                        m_item = manifest[idref]
                        spine.append(SpineItem(
                            idref=idref,
                            linear=linear,
                            href=m_item.href,
                            full_path=m_item.full_path
                        ))

            return EpubPackage(
                epub_path=epub_path,
                initial_sha256=initial_sha256,
                root_dir=temp_dir,
                opf_rel_path=opf_rel,
                opf_full_path=opf_full,
                opf_dir=opf_dir,
                manifest=manifest,
                spine=spine,
                metadata_xml=metadata_el,
                toc_item_id=toc_item_id,
                toc_href=toc_href,
                nav_href=nav_href
            )

        except Exception:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
            raise
