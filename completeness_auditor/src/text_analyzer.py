"""
Textual Completeness and Truncation Analyzer.
Inspects readable XHTML documents for truncated paragraphs, incomplete sentences,
unclosed quotes/brackets, broken character encoding, and missing content placeholders.
"""

import os
import re
from typing import List, Dict, Optional, Tuple, Any
import lxml.html

from .utils import AuditIssue, Severity, IssueCategory, get_logger, parse_html_tree
from .extractor import EpubPackage

logger = get_logger("TextAnalyzer")

# Suspicious placeholder markers
SUSPICIOUS_PLACEHOLDERS = [
    r"\[\s*(?:chapter|section|text|content|page|pages)\s+(?:missing|truncated|unavailable|lost|corrupted)\b[^\]]*\]",
    r"\[\s*todo\b[^\]]*\]",
    r"\[\s*insert\s+(?:text|chapter|image|here)\b[^\]]*\]",
    r"\[\s*(?:scan|ocr)\s+error\b[^\]]*\]",
    r"\b(?:text\s+truncated|chapter\s+incomplete|pages?\s+missing\s+from\s+original)\b"
]
PLACEHOLDER_REGEX = re.compile("|".join(SUSPICIOUS_PLACEHOLDERS), re.IGNORECASE)

# Dangling conjunctions / prepositions at paragraph endings
DANGLING_END_WORDS = {
    "and", "or", "but", "nor", "so", "for", "yet", "because", "although", "since",
    "if", "when", "that", "the", "a", "an", "with", "to", "from", "into", "onto",
    "at", "by", "of", "about", "between", "through", "under", "over"
}

TERMINAL_PUNCTUATION = {".", "!", "?", "”", '"', "’", "'", "…", "—", "-", ":", ";", ")", "]", "}"}

NON_NARRATIVE_HREF_TOKENS = (
    "cover", "title", "halftitle", "tp_", "_tp.", "dedication", "ded_", "_ded",
    "epigraph", "epi_", "_epi", "copyright", "copy", "cop_", "_cop", "imprint",
    "praise", "qts", "prs", "toc", "contents", "nav", "appendix", "apx",
    "glossary", "bib", "bibliography", "ack", "afterword", "about", "author",
    "ata", "bio", "person", "also", "adc", "ads", "colophon", "col_", "_col",
    "dramatis", "cast", "loc_", "_loc", "map", "notes", "nts", "footnote",
    "endnote", "next-reads", "follow_", "newsletter", "credit", "endpage",
    "welcome", "fb2info", "lexicon", "index", "fm", "bm", "prf", "preface",
    "foreword", "intro", "bonus", "excerpt", "_app", "app_", "app2",
    "otherworks", "dedicatoria",
)

NON_NARRATIVE_TEXT_MARKERS = (
    "copyright", "isbn", "published by", "all rights reserved", "bluesky",
    ".com", ".org", "translated by", "illustration", "also by", "books by",
    "other books", "other works", "about the author", "about the publisher", "table of contents",
    "acknowledgments", "acknowledgements", "dramatis personae", "glossary",
)


def _is_non_narrative_doc(href: str, raw_html: str, tree: lxml.html.HtmlElement) -> bool:
    """Returns True for frontmatter, backmatter, glossaries, notes, and divider cards."""
    base = os.path.basename(href).lower()
    if any(tok in base for tok in NON_NARRATIVE_HREF_TOKENS):
        return True
    head_nodes = tree.xpath("//title | //h1 | //h2")
    hdr_text = " ".join(h.text_content().strip().lower() for h in head_nodes[:3])
    return any(m in hdr_text for m in NON_NARRATIVE_TEXT_MARKERS)


class TextAnalyzer:
    """Analyzes narrative text continuity and truncation indicators."""

    def __init__(self, pkg: EpubPackage):
        self.pkg = pkg

    def _get_next_first_paragraph(self, spine_zero_idx: int) -> str:
        """Returns the first non-empty paragraph text of the following spine item, if any."""
        if spine_zero_idx + 1 >= len(self.pkg.spine):
            return ""
        nxt_href = self.pkg.spine[spine_zero_idx + 1].href
        nxt_path = self.pkg.resolve_path(nxt_href)
        if not os.path.isfile(nxt_path):
            return ""
        nxt_tree = parse_html_tree(self.pkg.read_text(nxt_href))
        for p in nxt_tree.xpath("//p | //div[not(div or p)]"):
            t = p.text_content().strip()
            if t:
                return t
        return ""

    def analyze(self) -> List[AuditIssue]:
        issues: List[AuditIssue] = []

        for idx, spine_item in enumerate(self.pkg.spine, 1):
            href = spine_item.href
            doc_path = self.pkg.resolve_path(href)
            if not os.path.isfile(doc_path):
                continue

            raw_html = self.pkg.read_text(href)
            tree = parse_html_tree(raw_html)
            is_non_narrative = _is_non_narrative_doc(href, raw_html, tree)

            # 1. Check for Mojibake / Replacement characters
            if "\ufffd" in raw_html or "ï¿½" in raw_html:
                issues.append(AuditIssue(
                    category=IssueCategory.TEXT,
                    severity=Severity.MEDIUM,
                    confidence=0.88,
                    description=f"Encoding glitch / Mojibake detected in {href}.",
                    file_path=href,
                    location_or_section=f"Spine index {idx}",
                    evidence="Document contains Unicode replacement character U+FFFD or raw replacement byte sequence."
                ))

            # 2. Check for explicit missing content placeholders
            p_matches = PLACEHOLDER_REGEX.findall(raw_html)
            if p_matches:
                for match in set(p_matches):
                    issues.append(AuditIssue(
                        category=IssueCategory.TEXT,
                        severity=Severity.HIGH,
                        confidence=0.98,
                        description=f"Explicit missing content placeholder detected in {href}: '{match}'",
                        file_path=href,
                        location_or_section=f"Spine index {idx}",
                        evidence=f"Text explicitly contains placeholder string '{match}'."
                    ))

            # 3. Inspect paragraphs
            paragraphs = tree.xpath("//p | //div[not(div or p)]")
            if not paragraphs:
                continue

            next_first_p = self._get_next_first_paragraph(idx - 1)
            for p_idx, p_elem in enumerate(paragraphs, 1):
                p_text = p_elem.text_content().strip()
                if not p_text or len(p_text) < 15:
                    continue

                # Check paragraph ending
                self._check_paragraph_ending(
                    href, idx, p_idx, p_text, paragraphs, issues,
                    is_non_narrative=is_non_narrative,
                    next_spine_first_p=next_first_p,
                )

                # Check unclosed quotes or brackets in long paragraphs
                self._check_unclosed_punctuation(href, idx, p_idx, p_text, issues)

        return issues

    def _check_paragraph_ending(
        self,
        href: str,
        spine_idx: int,
        p_idx: int,
        text: str,
        paragraphs: List[Any],
        issues: List[AuditIssue],
        is_non_narrative: bool = False,
        next_spine_first_p: str = "",
    ):
        """Detects mid-sentence truncated paragraphs, especially at chapter boundaries."""
        total_p = len(paragraphs)
        
        # Normalize Mojibake UTF-8/CP1252 quotes if present
        if 'â' in text:
            for mb_src, mb_dst in [
                ('â€œ', '“'), ('â€\x9d', '”'), ('â€ ', '”'), ('â€', '”'),
                ('â€™', '’'), ('â€”', '—'), ('â€“', '–'), ('â€¦', '…')
            ]:
                text = text.replace(mb_src, mb_dst)

        # Check if text ends with intentional dialogue trail-off / em-dash / ellipsis
        clean_end = re.sub(r'[\s"\'”’»›)\]\}\u201c\u201d\u2018\u2019\x80-\xff]+$', '', text)
        if any(text.rstrip().endswith(q) for q in [
            '—"', '—\'', '—”', '—’', '–"', '–\'', '–”', '–’', '--"', '--\'', '…"', '…”', '...\'', '..."',
            '—', '–', '…', '...', '--'
        ]):
            return

        if not clean_end:
            return

        last_term_char = clean_end[-1]
        tokens = clean_end.split()
        last_word = re.sub(r"[^a-zA-Z]", "", tokens[-1].lower()) if tokens else ""

        has_terminal = last_term_char in {".", "!", "?", "…", "—", "-", ":", ";"}

        # Case A: Paragraph ends with dangling conjunction / preposition without terminal punctuation
        if not has_terminal and last_word in DANGLING_END_WORDS:
            if is_non_narrative:
                return
            # Check if immediate next paragraph continues the sentence (OCR / soft paragraph break)
            if p_idx < total_p:
                next_p = paragraphs[p_idx].text_content().strip()
                if next_p:
                    first_char = next_p[0]
                    first_word = next_p.split()[0].lower() if next_p.split() else ''
                    if (first_char.islower() or first_char in {'"', "'", '“', '‘', '(', '['} or 
                        first_word in {'and', 'or', 'but', 'because', 'who', 'which', 'that', 'where', 'when', 'with', 'in', 'on', 'at', 'so', 'yet'}):
                        # Soft line break across paragraphs: text continues unbroken
                        return
            elif p_idx == total_p and next_spine_first_p:
                first_char = next_spine_first_p[0]
                if first_char.islower():
                    # Sentence continues cleanly into next split HTML file
                    return

            is_chapter_end = (p_idx == total_p)
            sev = Severity.HIGH if is_chapter_end else Severity.MEDIUM
            conf = 0.92 if is_chapter_end else 0.80
            loc = f"Chapter {spine_idx}, final paragraph" if is_chapter_end else f"Chapter {spine_idx}, paragraph {p_idx}"
            issues.append(AuditIssue(
                category=IssueCategory.TEXT,
                severity=sev,
                confidence=conf,
                description=f"Possible truncated paragraph in {href}: ends abruptly with dangling word '{last_word}'.",
                file_path=href,
                location_or_section=loc,
                evidence=f"Paragraph ends mid-sentence without terminal punctuation on word '{last_word}'.",
                excerpt=(text[-100:] if len(text) > 100 else text)
            ))
            return

        # Case B: Final paragraph of chapter does not end with terminal punctuation
        if not has_terminal and len(tokens) > 8 and p_idx == total_p:
            if is_non_narrative:
                return
            if next_spine_first_p and next_spine_first_p[0].islower():
                return
            # Check for non-narrative elements: dedications, epigraphs, character lists, copyright, signatures
            lower_text = text.lower()
            is_backmatter_or_meta = (
                any(k in lower_text for k in NON_NARRATIVE_TEXT_MARKERS) or
                any(k in lower_text for k in ['bluesky', 'volume', 'discord', 'chapter end notes', 'author note']) or
                clean_end[-1].isdigit() or  # year or isbn
                tokens[-1].lower() in ['end', 'fin', 'finis'] or
                'the end' in lower_text
            )
            if is_backmatter_or_meta:
                return

            issues.append(AuditIssue(
                category=IssueCategory.TEXT,
                severity=Severity.HIGH,
                confidence=0.88,
                description=f"Chapter {spine_idx} ({href}) ends abruptly without terminal punctuation.",
                file_path=href,
                location_or_section=f"Final paragraph of {href}",
                evidence=f"Last character before quotes/brackets is '{last_term_char}' instead of valid terminal punctuation.",
                excerpt=(text[-100:] if len(text) > 100 else text)
            ))

    def _check_unclosed_punctuation(
        self,
        href: str,
        spine_idx: int,
        p_idx: int,
        text: str,
        issues: List[AuditIssue]
    ):
        """Checks for unclosed quotes or brackets inside standalone paragraphs."""
        # Unclosed double quotes: count standard ASCII quotes
        ascii_quotes = text.count('"')
        if ascii_quotes % 2 != 0:
            # Single unclosed quote: in dialogue, multi-paragraph quotes can happen,
            # but if it starts with quote and has no closing, flag as potential LOW anomaly
            if text.startswith('"') and not text.endswith('"'):
                issues.append(AuditIssue(
                    category=IssueCategory.TEXT,
                    severity=Severity.LOW,
                    confidence=0.65,
                    description=f"Unclosed quotation mark in {href} (paragraph {p_idx}).",
                    file_path=href,
                    location_or_section=f"Chapter {spine_idx}, paragraph {p_idx}",
                    evidence=f"Paragraph opens dialogue quote but does not close it.",
                    excerpt=(text[:80] + "..." + text[-30:])
                ))

        # Unclosed brackets [ ... ]
        if text.count("[") > text.count("]"):
            issues.append(AuditIssue(
                category=IssueCategory.TEXT,
                severity=Severity.MEDIUM,
                confidence=0.75,
                description=f"Unclosed square bracket '[' in {href} (paragraph {p_idx}).",
                file_path=href,
                location_or_section=f"Chapter {spine_idx}, paragraph {p_idx}",
                evidence="Mismatch in opening and closing square brackets.",
                excerpt=text[:80]
            ))
