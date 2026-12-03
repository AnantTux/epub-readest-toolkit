"""
Book Ending and Final Section Analyzer.
Forensically analyzes the book's final chapters, narrative closure markers,
sentence completion, and detects abrupt endings or missing epilogues.
"""

import os
import re
from dataclasses import dataclass
from typing import List, Tuple, Optional
import lxml.html

from .utils import AuditIssue, Severity, IssueCategory, get_logger, parse_html_tree
from .extractor import EpubPackage
from .chapter_analyzer import ChapterInfo

logger = get_logger("EndingAnalyzer")

CLOSURE_PHRASES = [
    r"\bthe\s+end\b",
    r"\bfinis\b",
    r"\bfin\b",
    r"\bconclusion\b",
    r"\bepilogue\b",
    r"\bafterword\b",
    r"\bauthor'?s\s+note\b",
    r"\backnowledgments?\b",
    r"\bpostscript\b"
]
CLOSURE_REGEX = re.compile("|".join(CLOSURE_PHRASES), re.IGNORECASE)

DANGLING_END_WORDS = {
    "and", "or", "but", "nor", "so", "for", "yet", "because", "although", "since",
    "if", "when", "that", "the", "a", "an", "with", "to", "from", "into", "onto"
}


@dataclass
class EndingAssessment:
    last_chapter_title: str
    last_chapter_href: str
    last_paragraph_excerpt: str
    has_closure_marker: bool
    appears_complete: bool
    word_count: int


class EndingAnalyzer:
    """Analyzes the final section of an EPUB for narrative continuity and abrupt cuts."""

    def __init__(self, pkg: EpubPackage, chapters: List[ChapterInfo]):
        self.pkg = pkg
        self.chapters = chapters

    def _find_last_narrative_chapter(self) -> ChapterInfo:
        """Selects the final narrative chapter before trailing backmatter/appendices/about-author."""
        backmatter_kw = {
            'copyright', 'about the author', 'about author', 'afterword', 'acknowledgments',
            'acknowledgements', 'glossary', 'appendix', 'appendices', 'colophon', 'also by',
            'books by', 'other books', 'other works', 'title page', 'imprint', 'publisher', 'teaser',
            'preview', 'index', 'dramatis personae', 'cast of characters', 'map',
            'notes', 'bibliography', 'extras', 'lexicon', 'next-reads', 'next reads',
            'praise', 'dedication', 'toc', 'table of contents', 'contents',
        }
        backmatter_href_tokens = (
            'about', 'author', 'ata', 'copy', 'cop_', '_cop', 'ack', 'appendix', 'apx', '_app', 'app_', 'app2',
            'glossary', 'bib', 'notes', 'nts', 'index', 'praise', 'qts', 'next-reads',
            'colophon', 'also', 'otherworks', 'adc', 'ads', 'bm', 'dramatis', 'cast', 'toc',
        )
        for ch in reversed(self.chapters):
            lt = (ch.title or "").lower()
            lh = os.path.basename(ch.href).lower()
            if ch.word_count < 25 and not any(w in lt for w in ("epilogue", "chapter", "part")):
                continue
            if any(k in lt for k in backmatter_kw) or any(tok in lh for tok in backmatter_href_tokens):
                continue
            return ch
        return self.chapters[-1]

    def analyze(self) -> Tuple[Optional[EndingAssessment], List[AuditIssue]]:
        issues: List[AuditIssue] = []

        if not self.chapters:
            return None, issues

        # Target the final narrative chapter (before appendices/about-the-author)
        last_ch = self._find_last_narrative_chapter()
        doc_path = self.pkg.resolve_path(last_ch.href)
        if not os.path.isfile(doc_path):
            return None, issues

        raw_html = self.pkg.read_text(last_ch.href)
        tree = parse_html_tree(raw_html)

        # Extract paragraphs from final narrative chapter
        p_nodes = tree.xpath("//p | //div[not(div or p)]")
        paragraphs = [p.text_content().strip() for p in p_nodes if p.text_content().strip()]

        last_p = paragraphs[-1] if paragraphs else ""
        has_closure = bool(CLOSURE_REGEX.search(raw_html))
        appears_complete = True

        # Check final paragraph endings
        if last_p:
            clean_end = last_p.rstrip()
            tokens = clean_end.split()
            last_word = re.sub(r"[^a-zA-Z]", "", tokens[-1].lower()) if tokens else ""
            last_char = clean_end[-1] if clean_end else ""

            # Check if section or text is valid closure / backmatter
            lower_title = last_ch.title.lower()
            lower_href = last_ch.href.lower()
            lower_p = clean_end.lower()
            
            backmatter_kw = {
                'copyright', 'about the author', 'about author', 'afterword', 'acknowledgments',
                'acknowledgements', 'glossary', 'appendix', 'appendices', 'colophon', 'also by',
                'books by', 'other books', 'title page', 'imprint', 'publisher', 'teaser',
                'preview', 'omnibus', 'index', 'dramatis personae', 'cast of characters', 'map',
                'notes', 'bibliography', 'extras', 'lexicon', 'fanbook', 'wrap-up'
            }
            
            is_backmatter = (
                any(k in lower_title for k in backmatter_kw) or
                any(k in lower_href for k in backmatter_kw)
            )

            # Check for orphaned trailing part header / future chapter stub (e.g. "PART TWO ... 9 10 11 12")
            dangling_part_m = re.search(
                r"\bPART\s+(?:TWO|THREE|FOUR|FIVE|II|III|IV|V|[2-9])\b(?:\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|\d+|[A-Z][a-z]+,\s+[A-Z][a-z]+\s+\d+))*\s*$",
                clean_end,
            )
            if dangling_part_m and len(clean_end) - dangling_part_m.start() < 120:
                appears_complete = False
                issues.append(AuditIssue(
                    category=IssueCategory.ENDING,
                    severity=Severity.HIGH,
                    confidence=0.95,
                    description=f"Final narrative chapter '{last_ch.title}' ends with an orphaned upcoming section header/TOC stub ('{dangling_part_m.group(0).strip()}'), indicating missing subsequent part(s).",
                    file_path=last_ch.href,
                    location_or_section="Final paragraph of final narrative chapter",
                    evidence="Trailing section/part marker with no subsequent chapters in spine.",
                    excerpt=(last_p[-120:] if len(last_p) > 120 else last_p),
                ))

            is_valid_closure = (
                any(clean_end.endswith(q) for q in [
                    ".", "!", "?", "…", "...", "—", "–", "--", ":", ";",
                    "”", '"', "’", "'", ")", "]", "}",
                    '—"', '—\'', '—”', '—’', '–"', '–\'', '–”', '–’', '--"', '--\''
                ]) or
                last_char.isdigit() or # year (e.g. 1985, 2024), ISBN, or edition number
                any(lower_p.endswith(w) for w in ['the end', 'fin', 'finis', 'to be continued']) or
                any(k in lower_p for k in ['.com', '.org', '.net', '.social', '@', 'http']) or
                is_backmatter
            )

            # Critical: ends on dangling conjunction or mid-sentence
            if last_word in DANGLING_END_WORDS and not is_valid_closure:
                appears_complete = False
                issues.append(AuditIssue(
                    category=IssueCategory.ENDING,
                    severity=Severity.HIGH,
                    confidence=0.95,
                    description=f"Book ends abruptly mid-sentence on dangling word '{last_word}' in final narrative chapter '{last_ch.title}'.",
                    file_path=last_ch.href,
                    location_or_section="Final paragraph of the book",
                    evidence=f"Last paragraph ends abruptly with '{last_word}' without terminal punctuation.",
                    excerpt=(last_p[-120:] if len(last_p) > 120 else last_p)
                ))
            elif not is_valid_closure:
                appears_complete = False
                sev = Severity.HIGH if len(tokens) >= 6 else Severity.LOW
                issues.append(AuditIssue(
                    category=IssueCategory.ENDING,
                    severity=sev,
                    confidence=0.88 if sev == Severity.HIGH else 0.75,
                    description=f"Book's final narrative paragraph in '{last_ch.title}' lacks closing punctuation.",
                    file_path=last_ch.href,
                    location_or_section="Final sentence of the book",
                    evidence=f"Ends with character '{last_char}' instead of valid sentence terminator.",
                    excerpt=(last_p[-120:] if len(last_p) > 120 else last_p)
                ))

        assessment = EndingAssessment(
            last_chapter_title=last_ch.title,
            last_chapter_href=last_ch.href,
            last_paragraph_excerpt=(last_p[-150:] if len(last_p) > 150 else last_p),
            has_closure_marker=has_closure,
            appears_complete=appears_complete,
            word_count=last_ch.word_count
        )

        return assessment, issues
