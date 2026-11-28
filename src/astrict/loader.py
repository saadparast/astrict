"""
Astrict Rule Loader — YAML parsing with tribal knowledge metadata.

Uses ruamel.yaml to preserve comments (important for rule documentation).
Validates required fields and extracts full provenance information.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

from .model import (
    Layer,
    PatternType,
    Rule,
    RulePattern,
    RuleProvenance,
    RuleScope,
    Severity,
)

logger = logging.getLogger(__name__)

# Nested quantifier around an alternation/group — the classic ReDoS shape.
_REDOS_RISK = re.compile(r"(\([^)]*[+*][^)]*\)\s*[+*])|(\[[^\]]+\][+*]){2,}")


class RuleLoader:
    """Loads and validates Astrict rules from YAML files."""

    def __init__(self) -> None:
        # (path, message) for every rule file that could not be parsed.
        # Callers MUST surface these; see the note in load_file.
        self.load_errors: list[tuple[str, str]] = []

    def load_file(self, file_path: str | Path) -> list[Rule]:
        """Load rules from a single YAML file."""
        path = Path(file_path)
        if not path.exists():
            logger.warning(f"Rule file not found: {path}")
            return []

        try:
            from ruamel.yaml import YAML
            yaml = YAML()
            yaml.preserve_quotes = True

            with open(path) as f:
                data = yaml.load(f)

            if not data:
                return []

            return self._parse_rules_data(data, str(path))

        except ImportError:
            # Fallback to PyYAML
            import yaml
            with open(path) as f:
                data = yaml.safe_load(f)
            if not data:
                return []
            return self._parse_rules_data(data, str(path))

        except Exception as e:
            # Record it. Only logging was not enough: a rule file that failed
            # to parse used to vanish from the run while the report still said
            # "No violations found", so a broken GLOBAL security file became a
            # green build. Silent degradation to PASS is the worst failure mode
            # a linter has.
            logger.error(f"Failed to load rules from {path}: {e}")
            self.load_errors.append((str(path), str(e)))
            return []

    def load_directory(self, dir_path: str | Path) -> list[Rule]:
        """Load all rules from a .astrict directory."""
        dir_path = Path(dir_path)
        rules: list[Rule] = []

        # Load in order: global first, then team, then personal
        for filename in ["global.yaml", "team.yaml", "personal.yaml"]:
            filepath = dir_path / filename
            if filepath.exists():
                loaded = self.load_file(filepath)
                rules.extend(loaded)
                logger.info(f"Loaded {len(loaded)} rules from {filepath}")

        # Also load any additional .yaml files
        for filepath in sorted(dir_path.glob("*.yaml")):
            if filepath.name not in ("global.yaml", "team.yaml", "personal.yaml"):
                loaded = self.load_file(filepath)
                rules.extend(loaded)

        return rules

    def load_project(self, project_root: str | Path) -> list[Rule]:
        """Load all rules for a project (from .astrict/ directory)."""
        project_root = Path(project_root)
        astrict_dir = project_root / ".astrict"

        if not astrict_dir.exists():
            logger.warning(
                f"No .astrict directory found in {project_root}. "
                f"Run 'astrict init' to create one."
            )
            return []

        return self.load_directory(astrict_dir)

    def _parse_rules_data(self, data: dict | list, source: str) -> list[Rule]:
        """Parse raw YAML data into Rule objects."""
        rules_data = data
        if isinstance(data, dict):
            rules_data = data.get("rules", [])

        if not isinstance(rules_data, list):
            logger.warning(f"Expected list of rules in {source}")
            return []

        rules = []
        for i, rule_data in enumerate(rules_data):
            try:
                rule = self._parse_single_rule(rule_data, source, i)
                if rule:
                    rules.append(rule)
            except Exception as e:
                logger.error(f"Error parsing rule #{i} in {source}: {e}")

        return rules

    def _parse_single_rule(
        self,
        data: dict,
        source: str,
        index: int,
    ) -> Optional[Rule]:
        """Parse a single rule from YAML data."""
        if not isinstance(data, dict):
            return None

        # Support both flat and nested metadata format
        metadata = data.get("metadata", data)

        # Required fields
        rule_id = metadata.get("id")
        if not rule_id:
            logger.warning(f"Rule #{index} in {source} missing 'id'")
            return None

        # Parse layer
        layer_str = metadata.get("layer", "TEAM").upper()
        try:
            layer = Layer[layer_str]
        except KeyError:
            logger.warning(f"Unknown layer '{layer_str}' in rule {rule_id}")
            layer = Layer.TEAM

        # Parse severity
        severity_str = metadata.get("severity", "WARN").upper()
        try:
            severity = Severity[severity_str]
        except KeyError:
            logger.warning(f"Unknown severity '{severity_str}' in rule {rule_id}")
            severity = Severity.WARN

        # Parse provenance (tribal knowledge)
        provenance = RuleProvenance(
            author=str(metadata.get("author", "unknown")),
            created=str(metadata.get("created", "")),
            rationale=str(metadata.get("rationale", "")),
            updated=str(metadata.get("updated", "")),
            incident=str(metadata.get("incident", "")),
            decision_pr=str(metadata.get("decision_pr", "")),
            previous_violations=metadata.get("previous_violations", []),
            references=metadata.get("references", []),
            tags=metadata.get("tags", []),
            expires=str(metadata.get("expires", "")),
        )

        # Parse scope
        scope_data = metadata.get("scope", {}) or {}
        scope = RuleScope(
            include=scope_data.get("include", ["**/*"]),
            exclude=scope_data.get("exclude", []),
            languages=scope_data.get("languages", []),
        )

        # Parse pattern
        pattern_data = metadata.get("pattern", {}) or {}
        pattern_type_str = pattern_data.get("type", "simple")
        try:
            pattern_type = PatternType(pattern_type_str)
        except ValueError:
            pattern_type = PatternType.SIMPLE

        pattern = RulePattern(
            type=pattern_type,
            handler=str(pattern_data.get("handler", "")),
            args=dict(pattern_data.get("args", {}) or {}),
            query=str(pattern_data.get("query", "")),
            target=str(pattern_data.get("target", "")),
            target_matches=str(pattern_data.get("target_matches", "")),
            value_type=str(pattern_data.get("value_type", "")),
            conditions=pattern_data.get("conditions", []),
            ai_tool_patterns=pattern_data.get("ai_tool_patterns", []),
            correct_pattern=str(pattern_data.get("correct_pattern", "")),
        )

        # Build rule
        return Rule(
            id=rule_id,
            version=str(metadata.get("version", "1.0.0")),
            layer=layer,
            severity=severity,
            provenance=provenance,
            scope=scope,
            pattern=pattern,
            message=str(metadata.get("message", "")),
            description=str(metadata.get("description", "")),
            fix=str(metadata.get("fix", pattern_data.get("correct_pattern", ""))),
            test_cases=dict(metadata.get("test_cases", {}) or {}),
            enabled=metadata.get("enabled", True),
        )


class RuleValidator:
    """Validates rules for correctness and completeness."""

    def validate(self, rule: Rule) -> list[str]:
        """Validate a rule and return list of issues."""
        issues = []

        # Required fields
        if not rule.id:
            issues.append("Rule missing 'id'")
        if not rule.message:
            issues.append(f"Rule {rule.id}: missing 'message'")

        # ID format: should be "layer.name"
        if rule.id and "." not in rule.id:
            issues.append(
                f"Rule {rule.id}: id should be in format 'layer.name' "
                f"(e.g., 'global.no-eval')"
            )

        # Provenance warnings
        if rule.provenance.author == "unknown":
            issues.append(f"Rule {rule.id}: missing 'author' (required for accountability)")

        if not rule.provenance.rationale and rule.layer == Layer.TEAM:
            issues.append(
                f"Rule {rule.id}: TEAM rules SHOULD have a 'rationale' "
                f"explaining why the rule exists"
            )

        # Pattern must have something to match
        if (
            not rule.pattern.handler
            and not rule.pattern.query
            and not rule.pattern.target
            and not rule.pattern.target_matches
            and not rule.pattern.ai_tool_patterns
        ):
            issues.append(f"Rule {rule.id}: pattern has nothing to match")

        # AST rules must name a handler that exists.
        if rule.pattern.type == PatternType.AST:
            from .ast_rules import HANDLERS

            if not rule.pattern.handler:
                issues.append(f"Rule {rule.id}: type 'ast' requires a 'handler'")
            elif rule.pattern.handler not in HANDLERS:
                issues.append(
                    f"Rule {rule.id}: unknown handler '{rule.pattern.handler}'. "
                    f"Known: {', '.join(sorted(HANDLERS))}"
                )

        # Catch catastrophic regex before it hangs someone's CI.
        for raw in [*rule.pattern.ai_tool_patterns, rule.pattern.target_matches]:
            if not raw:
                continue
            try:
                re.compile(raw)
            except re.error as exc:
                issues.append(f"Rule {rule.id}: invalid regex {raw!r}: {exc}")
                continue
            if _REDOS_RISK.search(raw):
                issues.append(
                    f"Rule {rule.id}: regex {raw!r} has nested quantifiers and may "
                    f"hang on large files. Prefer an 'ast' handler."
                )

        # BLOCK rules carry the most risk, so they must be self-tested.
        if rule.severity == Severity.BLOCK and not rule.test_cases:
            issues.append(
                f"Rule {rule.id}: BLOCK rules should declare 'test_cases' "
                f"with pass/fail snippets (run 'astrict test')"
            )

        return issues

    def validate_all(self, rules: list[Rule]) -> dict[str, list[str]]:
        """Validate all rules, return dict of {rule_id: [issues]}."""
        results = {}
        for rule in rules:
            issues = self.validate(rule)
            if issues:
                results[rule.id] = issues
        return results


# Singleton loader
_loader: Optional[RuleLoader] = None


def get_loader() -> RuleLoader:
    """Get or create the global rule loader."""
    global _loader
    if _loader is None:
        _loader = RuleLoader()
    return _loader
