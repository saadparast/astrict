"""
Astrict Rule Model

Defines the data structures for rules, metadata, and violations.
Every rule carries its full provenance: who wrote it, why, and
what incident or decision it links to.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Layer(enum.Enum):
    """Authority layers — higher value = higher authority."""
    PERSONAL = 1
    TEAM = 2
    GLOBAL = 3

    def __gt__(self, other: "Layer") -> bool:
        return self.value > other.value

    def __ge__(self, other: "Layer") -> bool:
        return self.value >= other.value


class Severity(enum.Enum):
    """Enforcement levels — higher value = stricter."""
    NUDGE = 1
    WARN = 2
    BLOCK = 3

    def __gt__(self, other: "Severity") -> bool:
        return self.value > other.value

    def __ge__(self, other: "Severity") -> bool:
        return self.value >= other.value


class PatternType(enum.Enum):
    """How the rule's pattern is specified."""
    AST = "ast"              # Structural handler (preferred — see ast_rules.py)
    QUERY = "query"          # Tree-sitter S-expression query
    SIMPLE = "simple"        # Simple target name match (legacy, imprecise)
    REGEX = "regex"          # Regex on raw source (opt-in fallback only)
    AI_PATTERN = "ai_pattern"  # Legacy alias of REGEX, kept for 2.0.0 rule files


class LanguageCapability(enum.Enum):
    """
    How confident we are in AST detection for a language.
    Caps the maximum severity a rule can enforce.
    """
    FULL = "full"        # Can BLOCK  (Python)
    PARTIAL = "partial"  # Max WARN   (JavaScript/TypeScript)
    BASIC = "basic"      # Max NUDGE  (Go, Java — early support)


# ---------------------------------------------------------------------------
# Language Capability Matrix
# ---------------------------------------------------------------------------

LANGUAGE_CAPABILITIES: dict[str, LanguageCapability] = {
    "python": LanguageCapability.FULL,
    "javascript": LanguageCapability.PARTIAL,
    "typescript": LanguageCapability.PARTIAL,
    "go": LanguageCapability.BASIC,
    "java": LanguageCapability.BASIC,
    "rust": LanguageCapability.BASIC,
    "c": LanguageCapability.BASIC,
    "cpp": LanguageCapability.BASIC,
}

CAPABILITY_MAX_SEVERITY: dict[LanguageCapability, Severity] = {
    LanguageCapability.FULL: Severity.BLOCK,
    LanguageCapability.PARTIAL: Severity.WARN,
    LanguageCapability.BASIC: Severity.NUDGE,
}

# File extension → language mapping
EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
}


# ---------------------------------------------------------------------------
# Data Classes
# ---------------------------------------------------------------------------

@dataclass
class RuleProvenance:
    """
    Tribal knowledge metadata — the *culture layer*.
    This is what makes Astrict different from every other linter.
    """
    # Required
    author: str                          # "@github-handle" or email
    created: str                         # ISO 8601 date

    # Recommended
    rationale: str = ""                  # Multi-line: WHY this rule exists
    updated: str = ""                    # Last modification date

    # Tribal Knowledge (the differentiator)
    incident: str = ""                   # Link to post-mortem / incident ID
    decision_pr: str = ""               # Link to architectural decision PR
    previous_violations: list[str] = field(default_factory=list)

    # Documentation
    references: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    expires: str = ""                    # Auto-deprecation date


@dataclass
class RuleScope:
    """Which files a rule applies to."""
    include: list[str] = field(default_factory=lambda: ["**/*"])
    exclude: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)


@dataclass
class RulePattern:
    """How to detect violations."""
    type: PatternType = PatternType.SIMPLE

    # AST handler (type: ast) — the preferred, structural path.
    handler: str = ""            # e.g. "call_missing_kwarg"
    args: dict[str, Any] = field(default_factory=dict)
    query: str = ""              # Tree-sitter query string
    target: str = ""             # Simple target name
    target_matches: str = ""     # Regex for target names (e.g., "price|salary|balance")
    value_type: str = ""         # Expected type (e.g., "float", "string")
    conditions: list[str] = field(default_factory=list)  # Additional conditions

    # AI Code Pattern fields
    ai_tool_patterns: list[str] = field(default_factory=list)  # Common AI-generated patterns
    correct_pattern: str = ""    # What the code SHOULD look like


@dataclass
class Rule:
    """
    A single Astrict rule with full provenance.

    Every rule answers:
    - WHAT: pattern to detect
    - WHO: author attribution
    - WHY: rationale, incident link, decision PR
    - HOW BAD: severity level
    - WHERE: scope (files, languages)
    """
    # Identity
    id: str                              # "layer.descriptive-name"
    version: str = "1.0.0"

    # Authority
    layer: Layer = Layer.TEAM
    severity: Severity = Severity.WARN

    # Provenance (the culture)
    provenance: RuleProvenance = field(default_factory=lambda: RuleProvenance(
        author="unknown", created=datetime.now().isoformat()[:10]
    ))

    # Detection
    scope: RuleScope = field(default_factory=RuleScope)
    pattern: RulePattern = field(default_factory=RulePattern)

    # Output
    message: str = ""                    # What developers see
    description: str = ""                # Short summary
    fix: str = ""                        # Remediation snippet shown to humans and agents

    # Self-test cases: {"pass": ["..."], "fail": ["..."]}
    test_cases: dict[str, list[str]] = field(default_factory=dict)

    # State
    enabled: bool = True

    @property
    def is_ai_safety_rule(self) -> bool:
        """Whether this rule targets AI-generated code patterns."""
        return self.pattern.type == PatternType.AI_PATTERN or bool(
            self.pattern.ai_tool_patterns
        )

    def effective_severity(self, language: str) -> Severity:
        """
        Get the effective severity after language capability capping.

        Example: A BLOCK rule in JavaScript gets capped to WARN
        because JS detection is PARTIAL confidence.
        """
        capability = LANGUAGE_CAPABILITIES.get(language, LanguageCapability.BASIC)
        max_severity = CAPABILITY_MAX_SEVERITY[capability]

        if self.severity.value > max_severity.value:
            return max_severity
        return self.severity

    def severity_was_capped(self, language: str) -> bool:
        """Check if severity was reduced due to language capability."""
        return self.effective_severity(language) != self.severity


@dataclass
class Violation:
    """
    A detected rule violation with full context.

    Carries everything a developer needs to understand:
    - What went wrong
    - Who wrote the rule and why
    - What incident caused this rule to exist
    - How to fix it
    """
    rule: Rule
    file_path: str
    line: int
    column: int = 0
    end_line: int = 0
    end_column: int = 0
    matched_text: str = ""
    language: str = "python"
    note: str = ""            # Why the handler fired, e.g. "missing `timeout=`"
    suppressed_by: str = ""   # Set when an expiring bypass neutralised it

    # Computed at detection time
    effective_severity: Severity = Severity.WARN
    severity_capped: bool = False
    cap_reason: str = ""

    def __post_init__(self) -> None:
        self.effective_severity = self.rule.effective_severity(self.language)
        self.severity_capped = self.rule.severity_was_capped(self.language)
        if self.severity_capped:
            cap = LANGUAGE_CAPABILITIES.get(self.language, LanguageCapability.BASIC)
            self.cap_reason = (
                f"Capped from {self.rule.severity.name} to "
                f"{self.effective_severity.name} due to {self.language} "
                f"detection confidence ({cap.value})"
            )

    @property
    def is_blocking(self) -> bool:
        return self.effective_severity == Severity.BLOCK

    @property
    def display_severity(self) -> str:
        icons = {
            Severity.BLOCK: "🚫",
            Severity.WARN: "⚠️",
            Severity.NUDGE: "💡",
        }
        return f"{icons.get(self.effective_severity, '❓')} {self.effective_severity.name}"

    @property
    def display_layer(self) -> str:
        icons = {
            Layer.GLOBAL: "🔒",
            Layer.TEAM: "👥",
            Layer.PERSONAL: "👤",
        }
        return f"{icons.get(self.rule.layer, '❓')} {self.rule.layer.name}"


@dataclass
class ScanResult:
    """Result of scanning a project or file."""
    violations: list[Violation] = field(default_factory=list)
    files_scanned: int = 0
    rules_applied: int = 0
    scan_duration_ms: float = 0.0
    languages_detected: list[str] = field(default_factory=list)

    @property
    def blocking_violations(self) -> list[Violation]:
        return [v for v in self.violations if v.is_blocking]

    @property
    def warning_violations(self) -> list[Violation]:
        return [v for v in self.violations if v.effective_severity == Severity.WARN]

    @property
    def nudge_violations(self) -> list[Violation]:
        return [v for v in self.violations if v.effective_severity == Severity.NUDGE]

    @property
    def has_blocking(self) -> bool:
        return len(self.blocking_violations) > 0

    @property
    def exit_code(self) -> int:
        """0 = pass, 1 = blocking violations found."""
        return 1 if self.has_blocking else 0

    def summary(self) -> dict[str, Any]:
        return {
            "files_scanned": self.files_scanned,
            "rules_applied": self.rules_applied,
            "total_violations": len(self.violations),
            "blocking": len(self.blocking_violations),
            "warnings": len(self.warning_violations),
            "nudges": len(self.nudge_violations),
            "scan_duration_ms": round(self.scan_duration_ms, 2),
            "languages": self.languages_detected,
            "pass": not self.has_blocking,
        }


# Reverse of EXTENSION_TO_LANGUAGE: used to give in-memory snippets a
# plausible filename so path-scoped rules still apply to them.
LANGUAGE_EXTENSION: dict[str, str] = {
    "python": ".py",
    "javascript": ".js",
    "typescript": ".ts",
    "go": ".go",
    "java": ".java",
    "rust": ".rs",
    "c": ".c",
    "cpp": ".cpp",
}
