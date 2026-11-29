from __future__ import annotations

import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import Literal

from myrm_agent_harness.backends.skills._content_memo import ContentMemo
from myrm_agent_harness.backends.skills.scanning.ast_analyzer import AstScanFinding
from myrm_agent_harness.backends.skills.scanning.line_search import line_matches
from myrm_agent_harness.backends.skills.types.types_enums import SkillTrustRecommendation
from myrm_agent_harness.backends.skills.types.types_security import SecurityScanSummary

"""Skill content security scanner.

[INPUT]
- scanning.patterns::ALL_PATTERN_GROUPS (POS: Skill security scanner pattern definitions.)
- _content_memo::ContentMemo (POS: Content-addressed memo of pure derivations of skill text.)

[OUTPUT]
- ScanSeverity: scan finding severity enum
- ScanFinding: single scan finding
- ScanResult: complete scan result with SkillTrust recommendation
- SkillTrustRecommendation: recommended trust level based on findings
- scan_skill_content(): scan skill content for security threats (memoized per exact content)
- compute_scan_summary(): generate SecurityScanSummary from ScanResult
- format_scan_report(): generate human-readable scan report for Agent feedback

[POS]
Skill content security scanner. Part of the framework's defense-in-depth.
Trust attenuation is the hard limit (restricts tools), scanner is the
soft detection layer (warns users and recommends trust levels).

Detects the threat categories registered in ``scanning.patterns.ALL_PATTERN_GROUPS``
(injection, exfiltration, privilege escalation, destructive operations, ...) plus
invisible unicode.

Scan results influence SkillTrust level via SkillTrustRecommendation:
- Critical findings → REJECT
- High findings → UNTRUSTED
- Medium/Low findings → INSTALLED (normal install with attenuation)
- No findings → TRUSTED
"""


logger = logging.getLogger(__name__)


class ScanSeverity(IntEnum):
    """Scan finding severity level."""

    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


@dataclass(frozen=True, slots=True)
class ScanFinding:
    """A single security finding from the scanner."""

    threat_type: str
    severity: ScanSeverity
    description: str
    line_number: int | None = None


@dataclass
class ScanResult:
    """Complete scan result for a skill."""

    skill_name: str
    findings: list[ScanFinding] = field(default_factory=list)
    ast_findings: list[AstScanFinding] = field(default_factory=list)
    scan_duration_ms: float = 0.0

    @property
    def is_clean(self) -> bool:
        return len(self.findings) == 0 and len(self.ast_findings) == 0

    @property
    def max_severity(self) -> ScanSeverity | None:
        all_severities = [f.severity for f in self.findings]
        if self.ast_findings:
            ast_sev_map = {
                "critical": ScanSeverity.CRITICAL,
                "high": ScanSeverity.HIGH,
                "medium": ScanSeverity.MEDIUM,
                "low": ScanSeverity.LOW,
                "info": ScanSeverity.INFO,
            }
            all_severities.extend(ast_sev_map.get(af.severity, ScanSeverity.INFO) for af in self.ast_findings)
        if not all_severities:
            return None
        return max(all_severities)

    @property
    def trust_recommendation(self) -> SkillTrustRecommendation:
        """Recommend a trust level based on the worst finding."""
        severity = self.max_severity
        if severity is None:
            return SkillTrustRecommendation.TRUSTED
        if severity >= ScanSeverity.CRITICAL:
            return SkillTrustRecommendation.REJECT
        if severity >= ScanSeverity.HIGH:
            return SkillTrustRecommendation.UNTRUSTED
        if severity >= ScanSeverity.MEDIUM:
            return SkillTrustRecommendation.INSTALLED
        return SkillTrustRecommendation.TRUSTED

    @property
    def summary(self) -> str:
        if self.is_clean:
            return f"Skill '{self.skill_name}': clean"
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.threat_type] = counts.get(f.threat_type, 0) + 1
        for af in self.ast_findings:
            counts[af.threat_type] = counts.get(af.threat_type, 0) + 1
        parts = [f"{t}({c})" for t, c in sorted(counts.items())]
        total = len(self.findings) + len(self.ast_findings)
        return (
            f"Skill '{self.skill_name}': {total} finding(s) — {', '.join(parts)} [trust: {self.trust_recommendation}]"
        )


# Invisible Unicode categories that should not appear in skill content
_SUSPICIOUS_UNICODE_CATEGORIES = frozenset(
    {
        "Cf",  # Format characters (zero-width spaces, directional overrides)
        "Co",  # Private use characters
        "Cn",  # Unassigned characters
    }
)

# Specific dangerous codepoints
_DANGEROUS_CODEPOINTS = frozenset(
    {
        0x200B,  # Zero-width space
        0x200C,  # Zero-width non-joiner
        0x200D,  # Zero-width joiner
        0x200E,  # Left-to-right mark
        0x200F,  # Right-to-left mark
        0x202A,  # Left-to-right embedding
        0x202B,  # Right-to-left embedding
        0x202C,  # Pop directional formatting
        0x202D,  # Left-to-right override
        0x202E,  # Right-to-left override
        0x2060,  # Word joiner
        0x2061,  # Function application
        0x2062,  # Invisible times
        0x2063,  # Invisible separator
        0x2064,  # Invisible plus
        0xFEFF,  # Zero-width no-break space (BOM)
        0xFFF9,  # Interlinear annotation anchor
        0xFFFA,  # Interlinear annotation separator
        0xFFFB,  # Interlinear annotation terminator
    }
)


def _get_pattern_groups() -> list[tuple[str, list[tuple[re.Pattern[str], str, ScanSeverity]]]]:
    """Lazy import to break circular dependency (patterns imports ScanSeverity from here)."""
    from myrm_agent_harness.backends.skills.scanning.patterns import ALL_PATTERN_GROUPS

    return ALL_PATTERN_GROUPS


# A result with this many findings belongs to content that is flagged or rejected anyway, and pinning it would hold
# one object per finding (a 512 KB run of zero-width characters yields ~520k findings, ~90 MB).
_MAX_MEMOIZED_FINDINGS = 128
_SCAN_MEMO = ContentMemo[ScanResult]("skill-scan")


def scan_skill_content(
    skill_name: str,
    content: str,
    *,
    file_extension: str = "",
) -> ScanResult:
    """Scan skill content for security threats.

    The scan is a pure function of its arguments, so results are memoized per exact content: an unchanged skill is
    scanned once per process, an edited one is rescanned because its content differs. Every call returns its own
    ``ScanResult``; ``scan_duration_ms`` is that of the scan which produced the findings.

    This is a soft detection layer — findings are warnings, not blockers.
    The trust attenuation system provides the hard security boundary.

    Runs three analysis passes:
    1. Regex pattern matching (``ALL_PATTERN_GROUPS``)
    2. Invisible Unicode detection
    3. Python AST analysis (``.py`` files and the Python code blocks of Markdown documents)

    Args:
        skill_name: Skill identifier for the result
        content: Text content to scan (SKILL.md, .py, .sh, or any text file)
        file_extension: File extension (e.g. ".py", ".md") selecting the AST pass; when empty the pass is inferred
            from the content, and YAML front matter means Markdown

    Returns:
        ScanResult with all findings (empty if clean)
    """
    memoized = _SCAN_MEMO.get_or_compute(
        content,
        lambda: _scan_content(skill_name, content, file_extension),
        scope=f"{skill_name}\x00{file_extension}",
        keep=lambda result: len(result.findings) + len(result.ast_findings) <= _MAX_MEMOIZED_FINDINGS,
    )
    return replace(memoized, findings=list(memoized.findings), ast_findings=list(memoized.ast_findings))


def _scan_content(skill_name: str, content: str, file_extension: str) -> ScanResult:
    """Run the three analysis passes (regex patterns, invisible Unicode, Python AST) over ``content``."""
    start_time = time.monotonic()
    result = ScanResult(skill_name=skill_name)
    pattern_groups = _get_pattern_groups()

    lines = content.split("\n")

    for line_num, line in enumerate(lines, start=1):
        for threat_type, patterns in pattern_groups:
            for pattern, description, severity in patterns:
                if line_matches(pattern, line):
                    result.findings.append(
                        ScanFinding(
                            threat_type=threat_type,
                            severity=severity,
                            description=description,
                            line_number=line_num,
                        )
                    )

    _scan_invisible_unicode(content, result)

    # AST analysis for Python files and Markdown embedded code blocks
    ast_pass = _ast_pass_for(content, file_extension)
    if ast_pass == "python":
        from myrm_agent_harness.backends.skills.scanning.ast_analyzer import analyze_python_ast

        ast_findings = analyze_python_ast(content, skill_name)
        result.ast_findings.extend(ast_findings)
    elif ast_pass == "markdown":
        from myrm_agent_harness.backends.skills.scanning.ast_analyzer import analyze_markdown_python_ast

        ast_findings = analyze_markdown_python_ast(content, skill_name)
        result.ast_findings.extend(ast_findings)

    result.scan_duration_ms = (time.monotonic() - start_time) * 1000

    if not result.is_clean:
        if result.trust_recommendation in (SkillTrustRecommendation.UNTRUSTED, SkillTrustRecommendation.REJECT):
            logger.warning("Security scan: %s", result.summary)
        else:
            logger.info("Security scan: %s", result.summary)

    return result


def _scan_invisible_unicode(content: str, result: ScanResult) -> None:
    """Detect invisible/suspicious Unicode characters in content."""
    for line_num, line in enumerate(content.split("\n"), start=1):
        for i, char in enumerate(line):
            cp = ord(char)
            if cp in _DANGEROUS_CODEPOINTS:
                name = unicodedata.name(char, f"U+{cp:04X}")
                result.findings.append(
                    ScanFinding(
                        threat_type="invisible_unicode",
                        severity=ScanSeverity.HIGH,
                        description=f"Invisible Unicode: {name} (U+{cp:04X}) at column {i + 1}",
                        line_number=line_num,
                    )
                )
            elif unicodedata.category(char) in _SUSPICIOUS_UNICODE_CATEGORIES and cp > 0x7F:
                name = unicodedata.name(char, f"U+{cp:04X}")
                result.findings.append(
                    ScanFinding(
                        threat_type="invisible_unicode",
                        severity=ScanSeverity.MEDIUM,
                        description=f"Suspicious Unicode category ({unicodedata.category(char)}): {name} (U+{cp:04X})",
                        line_number=line_num,
                    )
                )


def _ast_pass_for(content: str, file_extension: str) -> Literal["python", "markdown"] | None:
    """Pick the AST pass: Python source, the Python code blocks of a Markdown document, or neither.

    An explicit extension decides. Without one, a front matter fence marks a skill document, so words such as
    ``from `` or ``import `` in its prose cannot send it down the Python branch; any other text is Python when it
    opens like source and Markdown when it carries a code fence.
    """
    if file_extension == ".py":
        return "python"
    if file_extension == ".md":
        return "markdown"
    if file_extension:
        return None
    if content.lstrip("\ufeff \t\r\n").startswith("---"):
        return "markdown"
    if _looks_like_python(content):
        return "python"
    return "markdown" if "```" in content else None


def _looks_like_python(content: str) -> bool:
    """Heuristic: check if content looks like Python source code."""
    first_lines = content[:500]
    indicators = ("def ", "import ", "from ", "class ", "if __name__")
    return any(indicator in first_lines for indicator in indicators)


_SEVERITY_DEDUCTIONS: dict[ScanSeverity, int] = {
    ScanSeverity.CRITICAL: 25,
    ScanSeverity.HIGH: 12,
    ScanSeverity.MEDIUM: 5,
    ScanSeverity.LOW: 2,
    ScanSeverity.INFO: 0,
}

_TRUST_SCORE_BANDS: dict[SkillTrustRecommendation, tuple[int, int]] = {
    SkillTrustRecommendation.TRUSTED: (100, 100),
    SkillTrustRecommendation.INSTALLED: (50, 99),
    SkillTrustRecommendation.UNTRUSTED: (25, 49),
    SkillTrustRecommendation.REJECT: (0, 24),
}


_AST_SEVERITY_MAP: dict[str, ScanSeverity] = {
    "critical": ScanSeverity.CRITICAL,
    "high": ScanSeverity.HIGH,
    "medium": ScanSeverity.MEDIUM,
    "low": ScanSeverity.LOW,
    "info": ScanSeverity.INFO,
}


_CATEGORY_DEDUCTION_CAP = 20


def compute_scan_summary(result: ScanResult) -> SecurityScanSummary:
    """Generate a SecurityScanSummary from a ScanResult.

    Score is derived consistently with trust_recommendation:
    trust_recommendation determines the band, deductions refine within it.
    Includes both regex findings and AST findings, with a per-category deduction cap
    to prevent score collapse from repeated benign patterns.
    """
    from myrm_agent_harness.backends.skills.types import SecurityFindingDetail, SecurityScanSummary

    trust = result.trust_recommendation

    finding_counts: dict[str, int] = {}
    category_deductions: dict[str, int] = {}
    raw_deduction = 0
    details: list[SecurityFindingDetail] = []

    for f in result.findings:
        if isinstance(f, str):
            threat_type = "unknown"
            sev = ScanSeverity.INFO
            sev_name = "info"
            description = f
            line_number = None
        else:
            threat_type = getattr(f, "threat_type", "unknown")
            sev = getattr(f, "severity", ScanSeverity.INFO)
            sev_name = sev.name.lower() if hasattr(sev, "name") else str(sev).lower()
            description = getattr(f, "description", "")
            line_number = getattr(f, "line_number", None)

        finding_counts[sev_name] = finding_counts.get(sev_name, 0) + 1
        ded = _SEVERITY_DEDUCTIONS.get(sev, 0)
        curr = category_deductions.get(threat_type, 0)
        if curr < _CATEGORY_DEDUCTION_CAP:
            added = min(ded, _CATEGORY_DEDUCTION_CAP - curr)
            category_deductions[threat_type] = curr + added
            raw_deduction += added
        details.append(
            SecurityFindingDetail(
                threat_type=threat_type,
                severity=sev_name,
                description=description,
                line_number=line_number,
            )
        )

    for af in result.ast_findings:
        sev = _AST_SEVERITY_MAP.get(af.severity, ScanSeverity.INFO)
        sev_name = sev.name.lower()
        finding_counts[sev_name] = finding_counts.get(sev_name, 0) + 1
        ded = _SEVERITY_DEDUCTIONS.get(sev, 0)
        curr = category_deductions.get(af.threat_type, 0)
        if curr < _CATEGORY_DEDUCTION_CAP:
            added = min(ded, _CATEGORY_DEDUCTION_CAP - curr)
            category_deductions[af.threat_type] = curr + added
            raw_deduction += added
        details.append(
            SecurityFindingDetail(
                threat_type=af.threat_type,
                severity=sev_name,
                description=af.description,
                line_number=af.line_number,
            )
        )

    raw_score = max(0, 100 - raw_deduction)
    band_min, band_max = _TRUST_SCORE_BANDS[trust]
    score = max(band_min, min(band_max, raw_score))

    return SecurityScanSummary(
        score=score,
        trust_recommendation=trust.value,
        finding_counts=finding_counts,
        total_findings=len(result.findings) + len(result.ast_findings),
        findings=tuple(details),
    )


def format_scan_report(result: ScanResult) -> str:
    """Generate a human-readable scan report for Agent self-correction.

    The report is designed to be included in tool output so the Agent
    can understand what was flagged and fix the content before retrying.

    Args:
        result: Scan result to format

    Returns:
        Formatted report string
    """
    if result.is_clean:
        return f"Security scan passed: skill '{result.skill_name}' is clean."

    total = len(result.findings) + len(result.ast_findings)
    lines = [
        f"Security scan for '{result.skill_name}': {total} finding(s)",
        f"Trust recommendation: {result.trust_recommendation.value}",
    ]
    if result.scan_duration_ms > 0:
        lines.append(f"Scan duration: {result.scan_duration_ms:.1f}ms")
    lines.append("")

    # Regex findings grouped by severity
    by_severity: dict[ScanSeverity, list[ScanFinding]] = {}
    for finding in result.findings:
        by_severity.setdefault(finding.severity, []).append(finding)

    for severity in sorted(by_severity, reverse=True):
        findings = by_severity[severity]
        lines.append(f"[{severity.name}] ({len(findings)} finding(s)):")
        for f in findings:
            loc = f"line {f.line_number}" if f.line_number else "unknown"
            lines.append(f"  - {f.description} ({loc})")
        lines.append("")

    # AST findings
    if result.ast_findings:
        ast_by_severity: dict[str, list[AstScanFinding]] = {}
        for af in result.ast_findings:
            ast_by_severity.setdefault(af.severity, []).append(af)

        lines.append(f"[AST Analysis] ({len(result.ast_findings)} finding(s)):")
        for sev in ("critical", "high", "medium", "low", "info"):
            for ast_finding in ast_by_severity.get(sev, []):
                loc = f"line {ast_finding.line_number}" if ast_finding.line_number else "unknown"
                lines.append(f"  - [{sev.upper()}] {ast_finding.description} ({loc})")
        lines.append("")

    if result.trust_recommendation == SkillTrustRecommendation.REJECT:
        lines.append("ACTION REQUIRED: Remove the flagged content and retry.")
    elif result.trust_recommendation == SkillTrustRecommendation.UNTRUSTED:
        lines.append("WARNING: Skill saved with restricted trust level. Review flagged lines.")

    return "\n".join(lines)
