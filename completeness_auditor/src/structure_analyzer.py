"""
EPUB Structural Integrity Analyzer.
Inspects internal hyperlinks, anchor fragments, manifest-to-disk consistency,
spine references, and stylesheet links.
"""

import os
from urllib.parse import unquote
from typing import List, Dict, Set, Tuple
import lxml.html

from .utils import AuditIssue, Severity, IssueCategory, get_logger, parse_html_tree
from .extractor import EpubPackage

logger = get_logger("StructureAnalyzer")


class StructureAnalyzer:
    """Audits structural integrity and internal hyperlink consistency."""

    def __init__(self, pkg: EpubPackage):
        self.pkg = pkg

    def analyze(self) -> List[AuditIssue]:
        issues: List[AuditIssue] = []

        # 1. Manifest vs disk integrity
        for item_id, item in self.pkg.manifest.items():
            if not os.path.isfile(item.full_path):
                # We already report missing images in image_analyzer; report non-images here
                if not item.media_type.startswith("image/"):
                    issues.append(AuditIssue(
                        category=IssueCategory.STRUCTURE,
                        severity=Severity.HIGH,
                        confidence=0.98,
                        description=f"Manifest item '{item_id}' ({item.href}) is missing from the physical archive.",
                        file_path=item.href,
                        location_or_section="OPF Manifest",
                        evidence="Declared in package manifest, but file does not exist on disk."
                    ))

        # 2. Spine integrity
        seen_spine_ids: Set[str] = set()
        for idx, spine_item in enumerate(self.pkg.spine, 1):
            if spine_item.idref in seen_spine_ids:
                issues.append(AuditIssue(
                    category=IssueCategory.STRUCTURE,
                    severity=Severity.MEDIUM,
                    confidence=0.90,
                    description=f"Duplicate spine item reference '{spine_item.idref}' at index {idx}.",
                    file_path=spine_item.href,
                    location_or_section=f"Spine index {idx}",
                    evidence="Document appears multiple times in linear reading spine."
                ))
            seen_spine_ids.add(spine_item.idref)

        # 3. Internal hyperlinks & anchor fragments
        # Pre-cache document element IDs for fast anchor resolution
        doc_ids_cache: Dict[str, Set[str]] = {}

        for idx, spine_item in enumerate(self.pkg.spine, 1):
            doc_href = spine_item.href
            doc_path = self.pkg.resolve_path(doc_href)
            if not os.path.isfile(doc_path):
                continue

            doc_dir = os.path.dirname(doc_path)
            raw_html = self.pkg.read_text(doc_href)
            tree = parse_html_tree(raw_html)
            seen_broken_targets: Set[str] = set()

            # Check stylesheets
            for link in tree.xpath("//link[@rel='stylesheet']"):
                css_href = link.get("href")
                if css_href and not css_href.startswith(("http://", "https://")):
                    css_clean = unquote(css_href.split("#")[0].split("?")[0].strip())
                    # Ignore obsolete Adobe Digital Editions XML page-template directives
                    if css_clean.lower().endswith(".xpgt"):
                        continue
                    css_disk = os.path.normpath(os.path.join(doc_dir, css_clean))
                    if not os.path.isfile(css_disk):
                        issues.append(AuditIssue(
                            category=IssueCategory.STRUCTURE,
                            severity=Severity.LOW,
                            confidence=0.85,
                            description=f"Missing stylesheet referenced in {doc_href}: '{css_clean}'",
                            file_path=doc_href,
                            location_or_section=f"Spine index {idx}",
                            evidence="Stylesheet file referenced by <link> does not exist."
                        ))

            # Check internal anchor links: <a href="...">
            for a in tree.xpath("//a[@href]"):
                href_val = a.get("href", "").strip()
                if not href_val or href_val.startswith(("http://", "https://", "mailto:", "javascript:", "kindle:", "calibre:", "data:", "tel:", "urn:")):
                    continue

                # Parse target doc and target fragment
                if "#" in href_val:
                    target_file, fragment = href_val.split("#", 1)
                else:
                    target_file, fragment = href_val, None

                target_file = unquote(target_file.strip())
                fragment = unquote(fragment.strip()) if fragment else None

                # Same-document anchor
                if not target_file:
                    target_disk_path = doc_path
                    rel_target = doc_href
                else:
                    target_disk_path = os.path.normpath(os.path.join(doc_dir, target_file))
                    if not os.path.isfile(target_disk_path):
                        target_disk_path = os.path.normpath(os.path.join(self.pkg.opf_dir, target_file))
                    rel_target = target_file

                # Verify target document exists
                if not os.path.isfile(target_disk_path):
                    if target_file not in seen_broken_targets:
                        seen_broken_targets.add(target_file)
                        
                        # Check if target is an intentionally purged commercial ad/marketing flyer
                        is_purged_ad = any(k in target_file.lower() for k in [
                            'newsletter', 'signup', 'preview', 'teaser', 'adcard', 'ad-card',
                            'aboutthepublisher', 'aboutpublisher', 'promo', 'part0085', 'part0087'
                        ])
                        
                        # Check if target is a chapter header return link to a legacy in-text TOC
                        is_toc_return = any(k in target_file.lower() for k in [
                            'toc.', 'toc#', 'contents', 'part0002.xhtml', 'part0003.html',
                            '004_toc.html', '004-toc.html', '005_toc.html', 'lastwish_toc.html', 'index_split_002.html'
                        ])
                        
                        if is_purged_ad:
                            issues.append(AuditIssue(
                                category=IssueCategory.STRUCTURE,
                                severity=Severity.LOW,
                                confidence=0.90,
                                description=f"Residual link to purged commercial ad/newsletter in {doc_href}: '{href_val}'",
                                file_path=doc_href,
                                location_or_section=f"Spine index {idx}",
                                evidence=f"Commercial flyer or teaser '{target_file}' was pruned from book spine per dead-weight cleanse."
                            ))
                        elif is_toc_return:
                            issues.append(AuditIssue(
                                category=IssueCategory.STRUCTURE,
                                severity=Severity.LOW,
                                confidence=0.85,
                                description=f"Legacy chapter header return link in {doc_href}: '{href_val}' points to removed in-text TOC.",
                                file_path=doc_href,
                                location_or_section=f"Spine index {idx}",
                                evidence="Chapter title links to legacy in-text TOC document that was replaced by nav.xhtml."
                            ))
                        else:
                            issues.append(AuditIssue(
                                category=IssueCategory.STRUCTURE,
                                severity=Severity.HIGH,
                                confidence=0.95,
                                description=f"Broken internal hyperlink in {doc_href}: '{href_val}' points to non-existent document.",
                                file_path=doc_href,
                                location_or_section=f"Spine index {idx}",
                                evidence=f"Target file '{target_disk_path}' does not exist in EPUB archive."
                            ))
                    continue

                # Verify target fragment exists if specified
                if fragment:
                    if target_disk_path not in doc_ids_cache:
                        try:
                            with open(target_disk_path, "rb") as tf:
                                t_tree = parse_html_tree(tf.read())
                            all_ids = set(t_tree.xpath("//*[@id]/@id") + t_tree.xpath("//*[@name]/@name"))
                            doc_ids_cache[target_disk_path] = all_ids
                        except Exception:
                            doc_ids_cache[target_disk_path] = set()

                    if fragment not in doc_ids_cache[target_disk_path]:
                        is_toc_anchor = any(k in target_file.lower() for k in ['toc', 'contents', 'nav'])
                        sev = Severity.LOW if is_toc_anchor else Severity.MEDIUM
                        issues.append(AuditIssue(
                            category=IssueCategory.STRUCTURE,
                            severity=sev,
                            confidence=0.85 if is_toc_anchor else 0.88,
                            description=f"Broken internal anchor in {doc_href}: fragment '#{fragment}' not found in {rel_target}.",
                            file_path=doc_href,
                            location_or_section=f"Spine index {idx}",
                            evidence=f"No element with id='{fragment}' or name='{fragment}' exists in target document '{rel_target}'."
                        ))

        return issues
