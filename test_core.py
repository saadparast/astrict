"""
Astrict Unit Tests — Core engine tests.

Tests rule loading, hierarchy resolution, severity capping,
metadata extraction, and violation detection.
"""

import pytest
from pathlib import Path
from astrict.core.model import (
    Layer,
    Severity,
    PatternType,
    LanguageCapability,
    Rule,
    RuleProvenance,
    RuleScope,
    RulePattern,
    Violation,
    ScanResult,
    LANGUAGE_CAPABILITIES,
)
from astrict.core.capabilities import resolve_severity, get_max_severity
from astrict.core.resolver import HierarchyResolver


# ---------------------------------------------------------------------------
# Model Tests
# ---------------------------------------------------------------------------

class TestLayer:
    def test_global_beats_team(self):
        assert Layer.GLOBAL > Layer.TEAM

    def test_team_beats_personal(self):
        assert Layer.TEAM > Layer.PERSONAL

    def test_global_beats_personal(self):
        assert Layer.GLOBAL > Layer.PERSONAL


class TestSeverity:
    def test_block_beats_warn(self):
        assert Severity.BLOCK > Severity.WARN

    def test_warn_beats_nudge(self):
        assert Severity.WARN > Severity.NUDGE


class TestRule:
    def _make_rule(self, **kwargs):
        defaults = {
            "id": "test.rule",
            "layer": Layer.TEAM,
            "severity": Severity.WARN,
            "provenance": RuleProvenance(author="@test", created="2026-01-01"),
            "message": "Test message",
        }
        defaults.update(kwargs)
        return Rule(**defaults)

    def test_effective_severity_python_no_cap(self):
        rule = self._make_rule(severity=Severity.BLOCK)
        assert rule.effective_severity("python") == Severity.BLOCK

    def test_effective_severity_js_capped(self):
        """JS BLOCK should be capped to WARN."""
        rule = self._make_rule(severity=Severity.BLOCK)
        assert rule.effective_severity("javascript") == Severity.WARN

    def test_effective_severity_go_capped(self):
        """Go BLOCK should be capped to NUDGE."""
        rule = self._make_rule(severity=Severity.BLOCK)
        assert rule.effective_severity("go") == Severity.NUDGE

    def test_severity_was_capped_true(self):
        rule = self._make_rule(severity=Severity.BLOCK)
        assert rule.severity_was_capped("javascript") is True

    def test_severity_was_capped_false(self):
        rule = self._make_rule(severity=Severity.WARN)
        assert rule.severity_was_capped("python") is False

    def test_is_ai_safety_rule(self):
        rule = self._make_rule(
            pattern=RulePattern(
                type=PatternType.AI_PATTERN,
                ai_tool_patterns=["some pattern"],
            )
        )
        assert rule.is_ai_safety_rule is True

    def test_not_ai_safety_rule(self):
        rule = self._make_rule()
        assert rule.is_ai_safety_rule is False


class TestViolation:
    def test_blocking_violation(self):
        rule = Rule(
            id="global.test",
            layer=Layer.GLOBAL,
            severity=Severity.BLOCK,
            provenance=RuleProvenance(author="@test", created="2026-01-01"),
        )
        v = Violation(rule=rule, file_path="test.py", line=1, language="python")
        assert v.is_blocking is True
        assert v.effective_severity == Severity.BLOCK

    def test_capped_violation(self):
        rule = Rule(
            id="global.test",
            layer=Layer.GLOBAL,
            severity=Severity.BLOCK,
            provenance=RuleProvenance(author="@test", created="2026-01-01"),
        )
        v = Violation(rule=rule, file_path="test.js", line=1, language="javascript")
        assert v.is_blocking is False
        assert v.effective_severity == Severity.WARN
        assert v.severity_capped is True
        assert "javascript" in v.cap_reason


class TestScanResult:
    def test_exit_code_pass(self):
        result = ScanResult(violations=[], files_scanned=10)
        assert result.exit_code == 0
        assert result.has_blocking is False

    def test_exit_code_fail(self):
        rule = Rule(
            id="global.test",
            layer=Layer.GLOBAL,
            severity=Severity.BLOCK,
            provenance=RuleProvenance(author="@test", created="2026-01-01"),
        )
        v = Violation(rule=rule, file_path="test.py", line=1, language="python")
        result = ScanResult(violations=[v], files_scanned=10)
        assert result.exit_code == 1
        assert result.has_blocking is True

    def test_summary(self):
        result = ScanResult(
            files_scanned=10,
            rules_applied=5,
            languages_detected=["python"],
        )
        s = result.summary()
        assert s["files_scanned"] == 10
        assert s["pass"] is True


# ---------------------------------------------------------------------------
# Capabilities Tests
# ---------------------------------------------------------------------------

class TestCapabilities:
    def test_python_full(self):
        assert LANGUAGE_CAPABILITIES["python"] == LanguageCapability.FULL

    def test_javascript_partial(self):
        assert LANGUAGE_CAPABILITIES["javascript"] == LanguageCapability.PARTIAL

    def test_resolve_python_block(self):
        sev, capped, reason = resolve_severity(Severity.BLOCK, "python")
        assert sev == Severity.BLOCK
        assert capped is False

    def test_resolve_js_block_capped(self):
        sev, capped, reason = resolve_severity(Severity.BLOCK, "javascript")
        assert sev == Severity.WARN
        assert capped is True
        assert "javascript" in reason.lower()

    def test_resolve_go_warn_capped(self):
        sev, capped, reason = resolve_severity(Severity.WARN, "go")
        assert sev == Severity.NUDGE
        assert capped is True

    def test_unknown_language_basic(self):
        sev, capped, reason = resolve_severity(Severity.BLOCK, "rust")
        assert sev == Severity.NUDGE
        assert capped is True


# ---------------------------------------------------------------------------
# Resolver Tests
# ---------------------------------------------------------------------------

class TestHierarchyResolver:
    def _make_rule(self, id, layer, severity):
        return Rule(
            id=id,
            layer=layer,
            severity=severity,
            provenance=RuleProvenance(author="@test", created="2026-01-01"),
        )

    def test_global_wins_over_team(self):
        resolver = HierarchyResolver()
        rules = [
            self._make_rule("team.no-eval", Layer.TEAM, Severity.WARN),
            self._make_rule("global.no-eval", Layer.GLOBAL, Severity.BLOCK),
        ]
        resolved = resolver.resolve_rules(rules)
        assert len(resolved) == 1
        assert resolved[0].layer == Layer.GLOBAL

    def test_team_wins_over_personal(self):
        resolver = HierarchyResolver()
        rules = [
            self._make_rule("personal.no-print", Layer.PERSONAL, Severity.NUDGE),
            self._make_rule("team.no-print", Layer.TEAM, Severity.WARN),
        ]
        resolved = resolver.resolve_rules(rules)
        assert len(resolved) == 1
        assert resolved[0].layer == Layer.TEAM

    def test_different_rules_kept(self):
        resolver = HierarchyResolver()
        rules = [
            self._make_rule("global.no-eval", Layer.GLOBAL, Severity.BLOCK),
            self._make_rule("team.no-print", Layer.TEAM, Severity.WARN),
        ]
        resolved = resolver.resolve_rules(rules)
        assert len(resolved) == 2

    def test_sorted_by_authority(self):
        resolver = HierarchyResolver()
        rules = [
            self._make_rule("personal.habit", Layer.PERSONAL, Severity.NUDGE),
            self._make_rule("global.security", Layer.GLOBAL, Severity.BLOCK),
            self._make_rule("team.standard", Layer.TEAM, Severity.WARN),
        ]
        resolved = resolver.resolve_rules(rules)
        assert resolved[0].layer == Layer.GLOBAL
        assert resolved[1].layer == Layer.TEAM
        assert resolved[2].layer == Layer.PERSONAL


# ---------------------------------------------------------------------------
# Rule Loader Tests
# ---------------------------------------------------------------------------

class TestRuleLoader:
    def test_load_valid_yaml(self, tmp_path):
        from astrict.rules.loader import RuleLoader

        rule_file = tmp_path / "test.yaml"
        rule_file.write_text('''
rules:
  - metadata:
      id: "team.test-rule"
      author: "@test-dev"
      created: "2026-01-01"
      incident: "2024-01-01-test"
      rationale: "Test rationale"
    layer: TEAM
    severity: WARN
    pattern:
      type: simple
      target: "dangerous_function"
    message: "Do not use dangerous_function"
''')

        loader = RuleLoader()
        rules = loader.load_file(rule_file)
        assert len(rules) == 1
        assert rules[0].id == "team.test-rule"
        assert rules[0].provenance.author == "@test-dev"
        assert rules[0].provenance.incident == "2024-01-01-test"
        assert rules[0].provenance.rationale == "Test rationale"
        assert rules[0].layer == Layer.TEAM
        assert rules[0].severity == Severity.WARN

    def test_load_ai_pattern_rule(self, tmp_path):
        from astrict.rules.loader import RuleLoader

        rule_file = tmp_path / "test.yaml"
        rule_file.write_text('''
rules:
  - metadata:
      id: "global.no-float-money"
      author: "security@co.com"
      created: "2026-01-01"
      rationale: "Float causes rounding errors in money"
    layer: GLOBAL
    severity: BLOCK
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "(?i)(price|amount)\\\\s*=\\\\s*\\\\d+\\\\.\\\\d+"
      correct_pattern: "from decimal import Decimal"
    message: "Do not use float for money"
''')

        loader = RuleLoader()
        rules = loader.load_file(rule_file)
        assert len(rules) == 1
        assert rules[0].is_ai_safety_rule is True
        assert rules[0].pattern.type == PatternType.AI_PATTERN
        assert len(rules[0].pattern.ai_tool_patterns) == 1

    def test_load_empty_file(self, tmp_path):
        from astrict.rules.loader import RuleLoader

        rule_file = tmp_path / "empty.yaml"
        rule_file.write_text("")

        loader = RuleLoader()
        rules = loader.load_file(rule_file)
        assert len(rules) == 0

    def test_load_missing_file(self):
        from astrict.rules.loader import RuleLoader

        loader = RuleLoader()
        rules = loader.load_file("/nonexistent/path.yaml")
        assert len(rules) == 0


class TestRuleValidator:
    def test_valid_rule(self):
        from astrict.rules.loader import RuleValidator

        rule = Rule(
            id="team.test",
            layer=Layer.TEAM,
            severity=Severity.WARN,
            provenance=RuleProvenance(
                author="@test",
                created="2026-01-01",
                rationale="Test rationale",
            ),
            pattern=RulePattern(target="test"),
            message="Test message",
        )
        validator = RuleValidator()
        issues = validator.validate(rule)
        assert len(issues) == 0

    def test_missing_author(self):
        from astrict.rules.loader import RuleValidator

        rule = Rule(
            id="team.test",
            provenance=RuleProvenance(author="unknown", created="2026-01-01"),
            pattern=RulePattern(target="test"),
            message="Test",
        )
        validator = RuleValidator()
        issues = validator.validate(rule)
        assert any("author" in i for i in issues)

    def test_missing_rationale_team(self):
        from astrict.rules.loader import RuleValidator

        rule = Rule(
            id="team.test",
            layer=Layer.TEAM,
            provenance=RuleProvenance(author="@test", created="2026-01-01"),
            pattern=RulePattern(target="test"),
            message="Test",
        )
        validator = RuleValidator()
        issues = validator.validate(rule)
        assert any("rationale" in i for i in issues)
