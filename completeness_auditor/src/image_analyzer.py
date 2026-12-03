"""
Image and Illustration Completeness Analyzer.
Audits image references in XHTML documents against physical assets and manifest entries,
detects missing resources, broken paths, and corrupt image files.
"""

import os
import io
import re
from urllib.parse import unquote
from typing import List, Dict, Set, Tuple
from PIL import Image
import lxml.html

from .utils import AuditIssue, Severity, IssueCategory, get_logger, parse_html_tree
from .extractor import EpubPackage

logger = get_logger("ImageAnalyzer")

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp"}


class ImageAnalyzer:
    """Audits image completeness and resource integrity."""

    def __init__(self, pkg: EpubPackage):
        self.pkg = pkg

    def analyze(self) -> Tuple[Dict[str, int], List[AuditIssue]]:
        issues: List[AuditIssue] = []
        referenced_images: Set[str] = set()
        missing_images: Set[str] = set()
        corrupt_images: Set[str] = set()

        # Build map of manifest image hrefs (normalized)
        manifest_image_hrefs = {
            item.href: item for item in self.pkg.manifest.values()
            if item.media_type.startswith("image/") or os.path.splitext(item.href)[1].lower() in IMAGE_EXTENSIONS
        }

        # 1. Audit XHTML references
        for idx, spine_item in enumerate(self.pkg.spine, 1):
            doc_href = spine_item.href
            doc_path = self.pkg.resolve_path(doc_href)
            if not os.path.isfile(doc_path):
                continue

            doc_dir = os.path.dirname(doc_path)
            raw_html = self.pkg.read_text(doc_href)
            tree = parse_html_tree(raw_html)

            # Find <img> tags and SVG <image> tags
            img_nodes = tree.xpath("//img | //*[local-name()='image']")
            for img in img_nodes:
                src = img.get("src") or img.get("{http://www.w3.org/1999/xlink}href") or img.get("href")
                if not src:
                    continue

                # Strip query strings and fragment identifiers
                clean_src = unquote(src.split("#")[0].split("?")[0].strip())
                if not clean_src:
                    continue

                referenced_images.add(clean_src)

                # Resolve target disk path
                cand1 = os.path.normpath(os.path.join(doc_dir, clean_src))
                cand2 = os.path.normpath(os.path.join(self.pkg.opf_dir, clean_src))
                cand3 = self.pkg.resolve_path(clean_src)
                target_disk_path = cand1 if os.path.isfile(cand1) else (cand2 if os.path.isfile(cand2) else cand3)

                if not os.path.isfile(target_disk_path):
                    missing_images.add(clean_src)
                    issues.append(AuditIssue(
                        category=IssueCategory.IMAGE,
                        severity=Severity.HIGH,
                        confidence=0.98,
                        description=f"Missing image asset referenced in {doc_href}: '{clean_src}'",
                        file_path=doc_href,
                        location_or_section=f"Spine item {idx}",
                        evidence=f"HTML tag <{img.tag}> references '{src}', but file does not exist on disk in the EPUB."
                    ))
                else:
                    # Validate decodability if not SVG
                    ext = os.path.splitext(target_disk_path)[1].lower()
                    if ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}:
                        try:
                            with open(target_disk_path, "rb") as f_img:
                                with Image.open(f_img) as pil_img:
                                    pil_img.verify()
                        except Exception as e:
                            corrupt_images.add(clean_src)
                            issues.append(AuditIssue(
                                category=IssueCategory.IMAGE,
                                severity=Severity.HIGH,
                                confidence=0.95,
                                description=f"Corrupt or unreadable image file in {doc_href}: '{clean_src}'",
                                file_path=clean_src,
                                location_or_section=f"Referenced in spine {idx}",
                                evidence=f"PIL image verification failed: {e}"
                            ))

        # 2. Check for missing manifest images on disk
        for m_href, m_item in manifest_image_hrefs.items():
            if not os.path.isfile(m_item.full_path) and not os.path.isfile(self.pkg.resolve_path(m_href)):
                if m_href not in missing_images:
                    missing_images.add(m_href)
                    issues.append(AuditIssue(
                        category=IssueCategory.IMAGE,
                        severity=Severity.MEDIUM,
                        confidence=0.90,
                        description=f"Manifest declares image item '{m_item.id}' ({m_href}) that is missing from physical archive.",
                        file_path=m_href,
                        location_or_section="OPF Manifest",
                        evidence="Declared in package manifest, but file is missing from archive."
                    ))

        # 3. Detect sequential figure/image gaps (e.g. fig01, fig02, fig04)
        gap_issues = self._detect_image_numbering_gaps(referenced_images)
        issues.extend(gap_issues)

        metrics = {
            "total_referenced": len(referenced_images),
            "missing": len(missing_images),
            "corrupt": len(corrupt_images),
            "manifest_total": len(manifest_image_hrefs)
        }

        return metrics, issues

    def _detect_image_numbering_gaps(self, images: Set[str]) -> List[AuditIssue]:
        """Detects missing image numbers in explicitly numbered image filenames (e.g. fig1, fig2, fig4)."""
        issues: List[AuditIssue] = []
        numbered_map: Dict[str, List[int]] = {}

        for img in images:
            bname = os.path.basename(img)
            name, _ = os.path.splitext(bname)
            # Find trailing or embedded number e.g. "fig01", "ill_02", "image3"
            m = re.match(r"^([a-zA-Z_-]+?)0*([0-9]+)$", name)
            if m:
                prefix = m.group(1).lower()
                num = int(m.group(2))
                numbered_map.setdefault(prefix, []).append(num)

        for prefix, nums in numbered_map.items():
            # Skip page-based illustration numbers and typographic dingbats
            if any(k in prefix for k in ["art_p", "art_insert", "art_mdash", "pg", "page", "emdash", "line", "bullet", "star", "divider", "spacer"]):
                continue

            sorted_nums = sorted(set(nums))
            if len(sorted_nums) >= 3:
                for i in range(len(sorted_nums) - 1):
                    curr_n = sorted_nums[i]
                    next_n = sorted_nums[i + 1]
                    if next_n > curr_n + 1 and (next_n - curr_n) <= 3:
                        missing = list(range(curr_n + 1, next_n))
                        miss_str = ", ".join(f"{prefix}{m}" for m in missing)
                        issues.append(AuditIssue(
                            category=IssueCategory.IMAGE,
                            severity=Severity.LOW,
                            confidence=0.70,
                            description=f"Possible missing illustration in numbering sequence: {miss_str}",
                            evidence=f"Series '{prefix}' has entries {curr_n} followed by {next_n}."
                        ))

        return issues
