"""
Master EPUB Completeness Auditor Orchestrator.
Coordinates read-only extraction, multi-category analysis, scoring, and report generation
with cryptographic invariance enforcement.
"""

import os
from dataclasses import dataclass
from typing import Dict, Any, List, Optional

from .utils import (
    AuditIssue, CompletenessClassification, calculate_sha256,
    verify_sha256_unmodified, get_logger
)
from .extractor import ReadOnlyExtractor, EpubPackage
from .metadata import MetadataInspector, BookMetadata
from .chapter_analyzer import ChapterAnalyzer, ChapterInfo
from .text_analyzer import TextAnalyzer
from .image_analyzer import ImageAnalyzer
from .structure_analyzer import StructureAnalyzer
from .ending_analyzer import EndingAnalyzer, EndingAssessment
from .completeness_scorer import CompletenessScorer
from .reporter import AuditReporter

logger = get_logger("Auditor")


@dataclass
class AuditResult:
    epub_path: str
    sha256: str
    metadata: BookMetadata
    chapters: List[ChapterInfo]
    issues: List[AuditIssue]
    classification: CompletenessClassification
    score: int
    score_details: Dict[str, Any]
    image_metrics: Dict[str, int]
    ending: Optional[EndingAssessment]
    reporter: AuditReporter


class EpubCompletenessAuditor:
    """Master audit coordinator."""

    def __init__(self, ai_assisted: bool = False, verbose: bool = False):
        self.ai_assisted = ai_assisted
        self.verbose = verbose

    def audit_epub(self, epub_path: str) -> AuditResult:
        """Executes a forensic read-only completeness audit on a single EPUB."""
        if not os.path.isfile(epub_path):
            raise FileNotFoundError(f"Input EPUB not found: {epub_path}")

        # Invariance: Compute pre-audit cryptographic hash
        initial_sha256 = calculate_sha256(epub_path)
        logger.info(f"Auditing EPUB: {os.path.basename(epub_path)} (SHA-256: {initial_sha256[:16]}...)")

        all_issues: List[AuditIssue] = []

        with ReadOnlyExtractor.extract(epub_path) as pkg:
            # 1. Metadata analysis
            metadata, meta_issues = MetadataInspector.inspect(pkg)
            all_issues.extend(meta_issues)

            # 2. Chapter completeness & reading sequence
            chapter_analyzer = ChapterAnalyzer(pkg)
            chapters, chapter_issues = chapter_analyzer.analyze()
            all_issues.extend(chapter_issues)

            # 3. Text continuity & truncation analysis
            text_analyzer = TextAnalyzer(pkg)
            text_issues = text_analyzer.analyze()
            all_issues.extend(text_issues)

            # 4. Image & illustration completeness
            image_analyzer = ImageAnalyzer(pkg)
            image_metrics, image_issues = image_analyzer.analyze()
            all_issues.extend(image_issues)

            # 5. Structural integrity & hyperlink audit
            structure_analyzer = StructureAnalyzer(pkg)
            structure_issues = structure_analyzer.analyze()
            all_issues.extend(structure_issues)

            # 6. Final chapter & ending verification
            ending_analyzer = EndingAnalyzer(pkg, chapters)
            ending, ending_issues = ending_analyzer.analyze()
            all_issues.extend(ending_issues)

        # Invariance: Verify post-audit cryptographic hash
        final_sha256 = calculate_sha256(epub_path)
        if initial_sha256 != final_sha256:
            raise RuntimeError(
                f"CRITICAL INTEGRITY VIOLATION: Source EPUB '{epub_path}' was modified during audit! "
                f"Initial SHA-256: {initial_sha256}, Post-audit SHA-256: {final_sha256}"
            )

        # 7. Classification and transparent scoring
        classification, score, score_details = CompletenessScorer.evaluate(
            issues=all_issues,
            total_chapters=len(chapters)
        )

        reporter = AuditReporter(
            metadata=metadata,
            chapters=chapters,
            issues=all_issues,
            classification=classification,
            score=score,
            score_details=score_details,
            image_metrics=image_metrics,
            ending=ending
        )

        return AuditResult(
            epub_path=epub_path,
            sha256=initial_sha256,
            metadata=metadata,
            chapters=chapters,
            issues=all_issues,
            classification=classification,
            score=score,
            score_details=score_details,
            image_metrics=image_metrics,
            ending=ending,
            reporter=reporter
        )
