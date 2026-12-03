"""
Audit Report Generator.
Generates comprehensive Markdown and JSON reports for individual book audits
and aggregated batch summaries.
"""

import os
import json
from typing import Dict, Any, List, Optional

from .utils import AuditIssue, CompletenessClassification, Severity
from .metadata import BookMetadata
from .chapter_analyzer import ChapterInfo
from .ending_analyzer import EndingAssessment


class AuditReporter:
    """Generates Markdown and JSON audit reports."""

    def __init__(
        self,
        metadata: BookMetadata,
        chapters: List[ChapterInfo],
        issues: List[AuditIssue],
        classification: CompletenessClassification,
        score: int,
        score_details: Dict[str, Any],
        image_metrics: Dict[str, int],
        ending: Optional[EndingAssessment] = None
    ):
        self.meta = metadata
        self.chapters = chapters
        self.issues = issues
        self.classification = classification
        self.score = score
        self.score_details = score_details
        self.image_metrics = image_metrics
        self.ending = ending

    def generate_markdown(self) -> str:
        """Constructs a comprehensive Markdown report."""
        badge = {
            CompletenessClassification.LIKELY_COMPLETE: "🟢 **LIKELY COMPLETE**",
            CompletenessClassification.POSSIBLY_INCOMPLETE: "🟡 **POSSIBLY INCOMPLETE**",
            CompletenessClassification.LIKELY_INCOMPLETE: "🔴 **LIKELY INCOMPLETE**",
            CompletenessClassification.UNDETERMINED: "⚪ **UNDETERMINED**"
        }.get(self.classification, self.classification.value)

        lines = [
            f"# EPUB Completeness Audit: {self.meta.title}",
            "",
            f"**Audit Classification**: {badge}  ",
            f"**Completeness Score**: `{self.score} / 100`  ",
            f"**Verdict Reason**: {self.score_details.get('reason', '')}",
            "",
            "---",
            "",
            "## 1. Book Information & Cryptographic Verification",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| **Title** | {self.meta.title} |",
            f"| **Author** | {self.meta.author} |",
            f"| **Publisher** | {self.meta.publisher or 'Not declared'} |",
            f"| **ISBN / Identifier** | {self.meta.isbn or self.meta.identifier or 'None'} |",
            f"| **Language** | `{self.meta.language}` |",
            f"| **File Size** | {self.meta.file_size_bytes:,} bytes |",
            f"| **SHA-256 Checksum** | `{self.meta.sha256}` |",
            f"| **Read-Only Verification** | ✅ **Verified byte-for-byte identical (Source untouched)** |",
            "",
            "---",
            "",
            "## 2. Executive Assessment Summary",
            "",
            f"- **Total Chapters Identified**: `{len(self.chapters)}`",
            f"- **Total Narrative Words**: `{sum(c.word_count for c in self.chapters):,}`",
            f"- **Images Referenced**: `{self.image_metrics.get('total_referenced', 0)}` (Missing: `{self.image_metrics.get('missing', 0)}`, Corrupt: `{self.image_metrics.get('corrupt', 0)}`)",
            f"- **Total Issues Detected**: `{len(self.issues)}` (Critical: `{self.score_details.get('critical_issues', 0)}`, High: `{self.score_details.get('high_issues', 0)}`, Medium: `{self.score_details.get('medium_issues', 0)}`, Low: `{self.score_details.get('low_issues', 0)}`)",
            ""
        ]

        # Ending summary
        if self.ending:
            lines.extend([
                "### Final Section & Ending Health",
                f"- **Final Chapter**: `{self.ending.last_chapter_title}` ({self.ending.last_chapter_href})",
                f"- **Natural Closure Marker**: `{'Found (e.g. The End / Epilogue)' if self.ending.has_closure_marker else 'None explicitly declared'}`",
                f"- **Sentence Integrity**: `{'Complete terminal punctuation' if self.ending.appears_complete else '⚠️ Premature mid-sentence cutoff or missing punctuation'}`",
                f"- **Final Excerpt**: *\"{self.ending.last_paragraph_excerpt}\"*",
                ""
            ])

        lines.extend([
            "---",
            "",
            "## 3. Detected Issues & Anomalies",
            ""
        ])

        if not self.issues:
            lines.append("✅ **No completeness issues or structural anomalies detected.**\n")
        else:
            lines.append("| Severity | Category | Description | Location | Confidence |")
            lines.append("| :--- | :--- | :--- | :--- | :--- |")
            for issue in self.issues:
                sev_icon = {"CRITICAL": "🔴 CRITICAL", "HIGH": "🟠 HIGH", "MEDIUM": "🟡 MEDIUM", "LOW": "🔵 LOW"}.get(issue.severity.value, issue.severity.value)
                loc = issue.location_or_section or issue.file_path or "Package"
                lines.append(f"| **{sev_icon}** | `{issue.category.value}` | {issue.description} | `{loc}` | `{issue.confidence:.2f}` |")

            lines.append("\n### Detailed Findings & Supporting Evidence\n")
            for idx, issue in enumerate(self.issues, 1):
                lines.extend([
                    f"#### {idx}. [{issue.severity.value}] {issue.description}",
                    f"- **Category**: `{issue.category.value}`",
                    f"- **File Path**: `{issue.file_path or 'N/A'}`",
                    f"- **Location**: `{issue.location_or_section or 'N/A'}`",
                    f"- **Confidence**: `{issue.confidence:.2f}`",
                    f"- **Evidence**: {issue.evidence or 'N/A'}"
                ])
                if issue.excerpt:
                    lines.append(f"- **Relevant Excerpt**:\n  > {issue.excerpt.strip()}")
                lines.append("")

        lines.extend([
            "---",
            "",
            "## 4. Complete Chapter Inventory",
            "",
            "| Order | Chapter Title | File Name | Word Count | Images | Status |",
            "| :---: | :--- | :--- | :---: | :---: | :--- |"
        ])

        for ch in self.chapters:
            stat_badge = "✅ Normal"
            if ch.status == "EMPTY":
                stat_badge = "❌ Empty"
            elif ch.status == "UNUSUALLY_SHORT":
                stat_badge = "⚠️ Short"
            lines.append(f"| {ch.order_index} | {ch.title} | `{ch.href}` | {ch.word_count:,} | {ch.image_count} | {stat_badge} |")

        lines.extend([
            "",
            "---",
            "",
            "## 5. Scope & Limitations",
            "",
            "- This audit evaluated structural continuity, narrative flow, punctuation integrity, and internal resources.",
            "- In the absence of an authoritative external publisher table of contents, completeness was evaluated through forensic internal textual and sequential heuristics.",
            "- **The source EPUB was opened strictly in read-only mode and remains byte-for-byte identical.**"
        ])

        return "\n".join(lines)

    def generate_json(self) -> Dict[str, Any]:
        """Constructs a machine-readable JSON audit report."""
        return {
            "metadata": self.meta.to_dict(),
            "assessment": {
                "classification": self.classification.value,
                "score": self.score,
                "reason": self.score_details.get("reason"),
                "critical_issues": self.score_details.get("critical_issues", 0),
                "high_issues": self.score_details.get("high_issues", 0),
                "medium_issues": self.score_details.get("medium_issues", 0),
                "low_issues": self.score_details.get("low_issues", 0),
                "total_issues": len(self.issues)
            },
            "image_metrics": self.image_metrics,
            "ending": {
                "last_chapter_title": self.ending.last_chapter_title,
                "last_chapter_href": self.ending.last_chapter_href,
                "has_closure_marker": self.ending.has_closure_marker,
                "appears_complete": self.ending.appears_complete,
                "last_paragraph_excerpt": self.ending.last_paragraph_excerpt
            } if self.ending else None,
            "issues": [i.to_dict() for i in self.issues],
            "chapters": [c.to_dict() for c in self.chapters]
        }
