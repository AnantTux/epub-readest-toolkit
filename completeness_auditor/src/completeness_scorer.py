"""
Completeness Scorer and Evidence-Based Classifier.
Synthesizes findings from all analysis categories into a transparent 4-tier classification
and category health score.
"""

from typing import List, Dict, Any, Tuple
from .utils import AuditIssue, Severity, IssueCategory, CompletenessClassification


class CompletenessScorer:
    """Computes transparent completeness score and evidence-based classification."""

    @staticmethod
    def evaluate(
        issues: List[AuditIssue],
        total_chapters: int
    ) -> Tuple[CompletenessClassification, int, Dict[str, Any]]:
        # Count issues by severity
        crit_count = sum(1 for i in issues if i.severity == Severity.CRITICAL)
        high_count = sum(1 for i in issues if i.severity == Severity.HIGH)
        med_count = sum(1 for i in issues if i.severity == Severity.MEDIUM)
        low_count = sum(1 for i in issues if i.severity == Severity.LOW)

        # Issues by category
        cat_high: Dict[str, int] = {}
        for i in issues:
            if i.severity in [Severity.HIGH, Severity.CRITICAL]:
                cat_high[i.category.value] = cat_high.get(i.category.value, 0) + 1

        # 1. Evidence-Based Classification
        ending_high = cat_high.get(IssueCategory.ENDING.value, 0)
        if total_chapters == 0:
            classification = CompletenessClassification.UNDETERMINED
            reason = "No narrative chapters could be extracted or identified in EPUB spine."
        elif crit_count > 0:
            classification = CompletenessClassification.LIKELY_INCOMPLETE
            reason = f"Identified {crit_count} critical structural failure(s), such as missing physical chapter documents."
        elif ending_high >= 1:
            classification = CompletenessClassification.LIKELY_INCOMPLETE
            reason = "Narrative ending appears truncated, mid-sentence, or missing subsequent part(s)."
        elif high_count >= 2 or (cat_high.get(IssueCategory.CHAPTER.value, 0) >= 1 and cat_high.get(IssueCategory.ENDING.value, 0) >= 1):
            classification = CompletenessClassification.LIKELY_INCOMPLETE
            reason = f"Multiple strong indicators of missing content detected ({high_count} high-severity findings across {len(cat_high)} categories)."
        elif high_count == 1 and med_count >= 5:
            classification = CompletenessClassification.LIKELY_INCOMPLETE
            reason = f"High-severity completeness issue combined with {med_count} structural/textual anomalies."
        elif high_count == 1:
            classification = CompletenessClassification.POSSIBLY_INCOMPLETE
            reason = "A significant issue was detected (e.g. missing chapter gap, broken image, or truncated section)."
        elif med_count >= 5:
            classification = CompletenessClassification.POSSIBLY_INCOMPLETE
            reason = f"Detected {med_count} medium-severity anomalies (e.g. broken internal anchors, short sections, or encoding glitches)."
        elif low_count > 0 or med_count > 0:
            classification = CompletenessClassification.LIKELY_COMPLETE
            reason = f"No significant missing content indicators found. {med_count + low_count} minor non-critical anomalies detected."
        else:
            classification = CompletenessClassification.LIKELY_COMPLETE
            reason = "All narrative chapters, images, textual sections, and structural links appear complete and unbroken."

        # 2. Transparent Numerical Scoring (0 - 100)
        base_score = 100
        base_score -= crit_count * 30
        base_score -= high_count * 15
        base_score -= med_count * 5
        base_score -= low_count * 1
        score = max(0, min(100, base_score))

        if score <= 25 and classification == CompletenessClassification.POSSIBLY_INCOMPLETE:
            classification = CompletenessClassification.LIKELY_INCOMPLETE

        details = {
            "score": score,
            "classification": classification.value,
            "reason": reason,
            "critical_issues": crit_count,
            "high_issues": high_count,
            "medium_issues": med_count,
            "low_issues": low_count,
            "total_issues": len(issues)
        }

        return classification, score, details
