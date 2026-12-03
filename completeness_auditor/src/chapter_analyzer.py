"""
Chapter Inventory and Completeness Analyzer.
Inspects chapter sequence, titles, word counts, TOC consistency, and detects
missing or skipped chapters in the narrative reading order.
"""

import os
import re
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Set, Any
import lxml.html
from lxml import etree

from .utils import AuditIssue, Severity, IssueCategory, get_logger, parse_html_tree
from .extractor import EpubPackage

logger = get_logger("ChapterAnalyzer")

def parse_roman(s: str) -> Optional[int]:
    """Parses any standard Roman numeral string into an integer."""
    roman_map = {'i': 1, 'v': 5, 'x': 10, 'l': 50, 'c': 100, 'd': 500, 'm': 1000}
    s = s.lower().strip()
    if not s or not all(c in roman_map for c in s):
        return None
    total = 0
    prev = 0
    for ch in reversed(s):
        val = roman_map[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if total > 0 else None

def parse_word_number(s: str) -> Optional[int]:
    """Parses English number words (e.g., 'one', 'twenty-one') into an integer."""
    s = s.lower().strip().replace("_", "-")
    units = {
        "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
        "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
        "nineteen": 19
    }
    tens = {
        "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90
    }
    if s in units:
        return units[s]
    if s in tens:
        return tens[s]
    for sep in ["-", " "]:
        if sep in s:
            parts = s.split(sep, 1)
            if parts[0] in tens and parts[1] in units:
                return tens[parts[0]] + units[parts[1]]
    return None

CHAPTER_NUM_REGEX = re.compile(
    r"\b(chapter|ch\.|book|part|section|volume|act)\s+([0-9]+|[ivxlcdm]+|[a-z-]+)\b",
    re.IGNORECASE
)


@dataclass
class ChapterInfo:
    order_index: int
    title: str
    href: str
    word_count: int
    image_count: int
    detected_number: Optional[int] = None
    kind: str = "chapter"
    status: str = "NORMAL"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_index": self.order_index,
            "title": self.title,
            "href": self.href,
            "word_count": self.word_count,
            "image_count": self.image_count,
            "detected_number": self.detected_number,
            "kind": self.kind,
            "status": self.status
        }


class ChapterAnalyzer:
    """Analyzes chapter sequence, inventory, and structural continuity."""

    def __init__(self, pkg: EpubPackage):
        self.pkg = pkg

    def analyze(self) -> Tuple[List[ChapterInfo], List[AuditIssue]]:
        issues: List[AuditIssue] = []
        chapters: List[ChapterInfo] = []

        # 1. Parse Table of Contents mapping (href -> title) and raw items
        toc_map, raw_toc_items = self._parse_toc()

        # 2. Inspect each spine document in reading order
        for idx, spine_item in enumerate(self.pkg.spine, 1):
            href = spine_item.href
            doc_path = self.pkg.resolve_path(href)

            if not os.path.isfile(doc_path):
                issues.append(AuditIssue(
                    category=IssueCategory.CHAPTER,
                    severity=Severity.CRITICAL,
                    confidence=0.99,
                    description=f"Spine item {idx} references missing physical document: {href}",
                    file_path=href,
                    location_or_section=f"Spine index {idx}",
                    evidence="Physical file does not exist in EPUB archive."
                ))
                continue

            raw_html = self.pkg.read_text(href)
            tree = parse_html_tree(raw_html)

            # Extract title: TOC title > <h1> > <h2> > <title> > filename
            title = toc_map.get(href) or toc_map.get(os.path.basename(href))
            if not title:
                headings = tree.xpath("//h1 | //h2 | //h3")
                if headings and headings[0].text_content().strip():
                    title = headings[0].text_content().strip()
                else:
                    titles = tree.xpath("//title")
                    if titles and titles[0].text_content().strip():
                        title = titles[0].text_content().strip()
                    else:
                        title = os.path.basename(href)

            # Parse chapter number and kind if present in title
            ch_num, ch_kind = self._extract_chapter_number(title)

            # Clean and count words
            full_text = tree.text_content()
            total_words = len(full_text.split())
            img_count = len(tree.xpath("//img | //*[local-name()='image']"))

            # Calculate body words from narrative elements (excluding headings and wrappers)
            body_elems = tree.xpath("//p | //blockquote | //li | //td | //div[contains(@class, 'para') or contains(@class, 'calibre') or contains(@class, 'text')]")
            body_text = " ".join(e.text_content().strip() for e in body_elems if e.text_content().strip())
            body_words = len(body_text.split())
            if body_words == 0 and total_words > 0:
                # Fallback: calculate text excluding heading tags
                tree_copy = parse_html_tree(raw_html)
                for h in tree_copy.xpath("//h1 | //h2 | //h3 | //h4 | //h5 | //h6 | //title"):
                    h.drop_tree()
                body_words = len(tree_copy.text_content().split())

            # Check if this document is a part divider / title card / frontmatter
            is_divider_or_frontmatter = any(k in title.lower() for k in [
                "cover", "title", "dedication", "epigraph", "copyright", "halftitle",
                "glossary", "appendix", "appendices", "index", "bibliography", "afterword",
                "author", "about", "note", "notes", "postscript", "part", "book", "act",
                "volume", "section", "division", "canto", "scene", "navigation",
                "contents", "table of contents", "toc", "interlude", "prelude", "prologue",
                "genesis", "epilogue", "acknowledgment", "acknowledgements", "credits", "inscription",
            ]) or any(k in os.path.basename(href).lower() for k in ["part", "divider", "section", "volume", "act", "interlude", "dedicatoria", "credits", "otherworks"])
            # If the entire document has very few words (< 25) and consists purely of heading tags (non-chapter divider card)
            is_chapter_title = ("chapter" in title.lower() or title.lower().startswith("ch.") or title.lower().startswith("ch "))
            is_heading_card = (total_words < 25 and body_words <= 3 and not is_chapter_title)

            # Determine status
            status = "NORMAL"
            if (total_words == 0 or (body_words == 0 and not is_divider_or_frontmatter and not is_heading_card)) and img_count == 0:
                status = "EMPTY"
                issues.append(AuditIssue(
                    category=IssueCategory.CHAPTER,
                    severity=Severity.HIGH,
                    confidence=0.95,
                    description=f"Chapter document '{title}' ({href}) is completely empty (no narrative body text or images).",
                    file_path=href,
                    location_or_section=f"Chapter {idx}",
                    evidence=f"Heading was '{title}', but no paragraph or narrative body text was found."
                ))
            elif total_words < 20 and img_count == 0 and not is_divider_or_frontmatter and not is_heading_card:
                status = "UNUSUALLY_SHORT"
                issues.append(AuditIssue(
                    category=IssueCategory.CHAPTER,
                    severity=Severity.MEDIUM,
                    confidence=0.70,
                    description=f"Chapter document '{title}' ({href}) is suspiciously short ({total_words} words).",
                    file_path=href,
                    location_or_section=f"Chapter {idx}",
                    evidence=f"Word count is only {total_words} words. Could indicate truncated or placeholder chapter.",
                    excerpt=full_text[:100]
                ))

            ch_info = ChapterInfo(
                order_index=idx,
                title=title,
                href=href,
                word_count=total_words,
                image_count=img_count,
                detected_number=ch_num,
                kind=ch_kind,
                status=status
            )
            chapters.append(ch_info)

        # 3. Detect chapter numbering gaps
        gap_issues = self._detect_sequence_gaps(chapters)
        issues.extend(gap_issues)

        # 4. Check TOC consistency
        toc_issues = self._verify_toc_consistency(raw_toc_items, chapters)
        issues.extend(toc_issues)

        # 5. Check multi-book omnibus word count sanity
        issues.extend(self._check_omnibus_volume_sanity(chapters))

        return chapters, issues

    def _check_omnibus_volume_sanity(self, chapters: List[ChapterInfo]) -> List[AuditIssue]:
        """Flags declared N-book omnibuses/boxed sets whose total word count is implausibly small."""
        issues: List[AuditIssue] = []
        title_str = ""
        if self.pkg.metadata_xml is not None:
            t_nodes = self.pkg.metadata_xml.xpath(".//*[local-name()='title']")
            if t_nodes and t_nodes[0].text:
                title_str = t_nodes[0].text.strip()
        if not title_str:
            return issues
        m = re.search(r"\b(\d+)\s*[-–]?\s*book\s+(?:omnibus|bundle|boxed\s+set|collection|set)\b", title_str, re.I)
        if not m:
            return issues
        n_books = int(m.group(1))
        total_words = sum(ch.word_count for ch in chapters)
        if n_books >= 3 and total_words < n_books * 45000:
            issues.append(AuditIssue(
                category=IssueCategory.CHAPTER,
                severity=Severity.HIGH,
                confidence=0.90,
                description=f"Declared {n_books}-book omnibus '{title_str}' has only {total_words:,} words (~{total_words // n_books:,}/book), suggesting missing volumes or truncated text.",
                location_or_section="Whole Book Word Count",
                evidence=f"Expected >= {n_books * 45000:,} words for {n_books} full-length volumes; found {total_words:,}.",
            ))
        return issues

    def _extract_chapter_number(self, title: str) -> Tuple[Optional[int], str]:
        """Extracts an integer number and hierarchy kind (e.g. 'chapter', 'part', 'book')."""
        m = CHAPTER_NUM_REGEX.search(title)
        if not m:
            lead_m = re.match(r"^([0-9]+)\s*[-:]\s*", title)
            if lead_m:
                try:
                    return int(lead_m.group(1)), "chapter"
                except ValueError:
                    pass
            return None, "other"

        prefix = m.group(1).lower()
        if prefix.startswith("ch"):
            kind = "chapter"
        elif prefix.startswith("book"):
            kind = "book"
        elif prefix.startswith("part"):
            kind = "part"
        elif prefix.startswith("act"):
            kind = "act"
        else:
            kind = prefix

        val = m.group(2).lower()
        if val.isdigit():
            return int(val), kind
        r_num = parse_roman(val)
        if r_num is not None:
            return r_num, kind
        w_num = parse_word_number(val)
        if w_num is not None:
            return w_num, kind
        return None, kind

    def _detect_sequence_gaps(self, chapters: List[ChapterInfo]) -> List[AuditIssue]:
        """Identifies suspicious gaps in numbered chapter sequences."""
        issues: List[AuditIssue] = []
        numbered_chapters = [
            (ch.order_index, ch.detected_number, ch.title, ch.href)
            for ch in chapters
            if ch.detected_number is not None and ch.kind == "chapter"
        ]

        if len(numbered_chapters) < 3:
            # Too few numbered chapters to reliably infer an arithmetic sequence
            return issues

        for i in range(len(numbered_chapters) - 1):
            curr_idx, curr_num, curr_title, curr_href = numbered_chapters[i]
            next_idx, next_num, next_title, next_href = numbered_chapters[i + 1]

            # Gaps of 1 or more (e.g. 2 -> 4 means 3 is missing)
            if next_num > curr_num + 1 and (next_num - curr_num) <= 5:
                missing_range = list(range(curr_num + 1, next_num))
                missing_str = ", ".join(str(n) for n in missing_range)
                issues.append(AuditIssue(
                    category=IssueCategory.CHAPTER,
                    severity=Severity.HIGH,
                    confidence=0.92,
                    description=f"Suspicious gap in chapter numbering: Chapter(s) {missing_str} appear to be missing between '{curr_title}' and '{next_title}'.",
                    file_path=next_href,
                    location_or_section=f"Between spine index {curr_idx} and {next_idx}",
                    evidence=f"Chapter {curr_num} is followed directly by Chapter {next_num} without Chapter {missing_str} in between."
                ))

        return issues

    def _parse_toc(self) -> Tuple[Dict[str, str], List[Tuple[str, str, str]]]:
        """Extracts table of contents entries from NCX or EPUB 3 Nav.
        Returns:
            toc_map: Dict mapping href and basename to title for chapter title extraction.
            raw_toc_items: List of (raw_href, title, base_dir) for consistency verification.
        """
        toc_map: Dict[str, str] = {}
        raw_toc_items: List[Tuple[str, str, str]] = []

        # A. Try NCX
        if self.pkg.toc_href:
            ncx_path = self.pkg.resolve_path(self.pkg.toc_href)
            ncx_dir = os.path.dirname(ncx_path)
            if os.path.isfile(ncx_path):
                try:
                    tree = etree.parse(ncx_path)
                    for navpoint in tree.xpath("//*[local-name()='navPoint']"):
                        text_el = navpoint.xpath(".//*[local-name()='navLabel']/*[local-name()='text']")
                        content_el = navpoint.xpath(".//*[local-name()='content']")
                        if text_el and content_el:
                            title = text_el[0].text.strip() if text_el[0].text else ""
                            raw_src = content_el[0].get("src", "").strip()
                            src_no_frag = raw_src.split("#")[0].strip()
                            if src_no_frag and title:
                                toc_map[src_no_frag] = title
                                toc_map[os.path.basename(src_no_frag)] = title
                                raw_toc_items.append((src_no_frag, title, ncx_dir))
                except Exception as e:
                    logger.debug(f"Error parsing NCX: {e}")

        # B. Try EPUB 3 Nav
        if self.pkg.nav_href:
            nav_path = self.pkg.resolve_path(self.pkg.nav_href)
            nav_dir = os.path.dirname(nav_path)
            if os.path.isfile(nav_path):
                try:
                    raw_nav = self.pkg.read_text(self.pkg.nav_href)
                    nav_tree = parse_html_tree(raw_nav)
                    for a in nav_tree.xpath("//a[@href]"):
                        raw_src = a.get("href", "").strip()
                        src_no_frag = raw_src.split("#")[0].strip()
                        text = a.text_content().strip()
                        if src_no_frag and text:
                            toc_map.setdefault(src_no_frag, text)
                            toc_map.setdefault(os.path.basename(src_no_frag), text)
                            raw_toc_items.append((src_no_frag, text, nav_dir))
                except Exception as e:
                    logger.debug(f"Error parsing Nav: {e}")

        return toc_map, raw_toc_items

    def _verify_toc_consistency(
        self,
        raw_toc_items: List[Tuple[str, str, str]],
        chapters: List[ChapterInfo]
    ) -> List[AuditIssue]:
        """Checks for broken references or severe inconsistencies between TOC and spine."""
        issues: List[AuditIssue] = []
        verified_targets: Set[str] = set()

        for src, title, base_dir in raw_toc_items:
            if src in verified_targets:
                continue
            verified_targets.add(src)

            # Check if referenced file exists in archive relative to TOC doc or OPF
            target_path = os.path.normpath(os.path.join(base_dir, src))
            if not os.path.isfile(target_path):
                target_path = self.pkg.resolve_path(src)

            if not os.path.isfile(target_path):
                # Distinguish narrative chapters from frontmatter/backmatter navigation items
                is_frontmatter_or_promo = any(k in title.lower() for k in [
                    "cover", "copyright", "title page", "titlepage", "also by", "other titles",
                    "about the author", "about the publisher", "newsletter", "advertisement",
                    "ad", "praise", "table of contents", "toc", "contents"
                ])
                sev = Severity.MEDIUM if is_frontmatter_or_promo else Severity.HIGH
                issues.append(AuditIssue(
                    category=IssueCategory.CHAPTER,
                    severity=sev,
                    confidence=0.90,
                    description=f"Table of contents item '{title}' points to non-existent document: {src}",
                    file_path=src,
                    location_or_section="Table of Contents",
                    evidence="Document referenced in TOC is not present in the EPUB manifest or filesystem."
                ))

        return issues
