"""
Astrict Engine — Rule execution and violation detection.

The engine takes parsed files and rules, runs detection,
and produces violations with full provenance context.
"""

from __future__ import annotations

import fnmatch
import logging
import re
import time
from pathlib import Path
from typing import Optional

from model import (
    Layer,
    PatternType,
    Rule,
    RulePattern,
    ScanResult,
    Severity,
    Violation,
)
from parser import ParsedFile, get_parser
from resolver import HierarchyResolver

logger = logging.getLogger(__name__)


class Engine:
    """
    The Astrict analysis engine.

    Scans source files against rules and produces violations
    with full tribal knowledge context.
    """

    def __init__(self) -> None:
        self.parser = get_parser()
        self.resolver = HierarchyResolver()

    def scan_file(
        self,
        file_path: str | Path,
        rules: list[Rule],
        project_root: Optional[Path] = None,
    ) -> list[Violation]:
        """
        Scan a single file against a set of rules.

        Returns violations found, with provenance attached.
        """
        parsed = self.parser.parse_file(file_path)
        if parsed is None:
            return []

        # Filter rules applicable to this file
        rel_path = str(file_path)
        if project_root:
            try:
                rel_path = str(Path(file_path).relative_to(project_root))
            except ValueError:
                pass

        applicable_rules = self._filter_rules_for_file(
            rules, rel_path, parsed.language
        )

        if not applicable_rules:
            return []

        # Resolve hierarchy
        resolved_rules = self.resolver.resolve_rules(applicable_rules)
        resolved_rules = self.resolver.filter_enabled(resolved_rules)

        # Run each rule
        violations: list[Violation] = []
        for rule in resolved_rules:
            try:
                rule_violations = self._check_rule(parsed, rule, rel_path)
                violations.extend(rule_violations)
            except Exception as e:
                logger.error(f"Error checking rule {rule.id} on {file_path}: {e}")

        # Resolve duplicate violations
        return self.resolver.resolve_violations(violations)

    def scan_project(
        self,
        project_root: str | Path,
        rules: list[Rule],
        exclude_dirs: Optional[list[str]] = None,
    ) -> ScanResult:
        """
        Scan an entire project directory.

        Returns a ScanResult with all violations, statistics,
        and provenance information.
        """
        start_time = time.time()
        project_root = Path(project_root)

        if exclude_dirs is None:
            exclude_dirs = [
                "__pycache__", ".git", "node_modules", "venv", ".venv",
                ".tox", ".mypy_cache", ".pytest_cache", "dist", "build",
                ".eggs", ".astrict",
            ]

        # Discover files
        all_files = self._discover_files(project_root, exclude_dirs)

        # Scan each file
        all_violations: list[Violation] = []
        languages_seen: set[str] = set()
        files_scanned = 0

        for file_path in all_files:
            lang = self.parser.detect_language(file_path)
            if lang:
                languages_seen.add(lang)
                violations = self.scan_file(file_path, rules, project_root)
                all_violations.extend(violations)
                files_scanned += 1

        elapsed_ms = (time.time() - start_time) * 1000

        return ScanResult(
            violations=all_violations,
            files_scanned=files_scanned,
            rules_applied=len(rules),
            scan_duration_ms=elapsed_ms,
            languages_detected=sorted(languages_seen),
        )

    def _filter_rules_for_file(
        self,
        rules: list[Rule],
        rel_path: str,
        language: str,
    ) -> list[Rule]:
        """Filter rules that apply to a specific file."""
        applicable = []
        for rule in rules:
            # Check language filter
            if rule.scope.languages and language not in rule.scope.languages:
                continue

            # Check include patterns
            if rule.scope.include:
                included = any(
                    fnmatch.fnmatch(rel_path, pat)
                    for pat in rule.scope.include
                )
                if not included:
                    # Check if the default "**/*" pattern is the only one
                    if rule.scope.include != ["**/*"]:
                        continue

            # Check exclude patterns
            if rule.scope.exclude:
                excluded = any(
                    fnmatch.fnmatch(rel_path, pat)
                    for pat in rule.scope.exclude
                )
                if excluded:
                    continue

            applicable.append(rule)

        return applicable

    def _check_rule(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """Check a single rule against a parsed file."""
        pattern = rule.pattern

        if pattern.type == PatternType.QUERY:
            return self._check_query_pattern(parsed, rule, rel_path)
        elif pattern.type == PatternType.SIMPLE:
            return self._check_simple_pattern(parsed, rule, rel_path)
        elif pattern.type == PatternType.REGEX:
            return self._check_regex_pattern(parsed, rule, rel_path)
        elif pattern.type == PatternType.AI_PATTERN:
            return self._check_ai_pattern(parsed, rule, rel_path)
        else:
            logger.warning(f"Unknown pattern type: {pattern.type}")
            return []

    def _check_query_pattern(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """Run a tree-sitter query pattern."""
        violations = []

        if not rule.pattern.query:
            return violations

        try:
            captures = parsed.run_query(rule.pattern.query)

            for node, capture_name in captures:
                # Check conditions if any
                if rule.pattern.conditions:
                    node_text = parsed.find_node_text(node)
                    if not self._check_conditions(
                        rule.pattern.conditions, node_text, node
                    ):
                        continue

                violations.append(Violation(
                    rule=rule,
                    file_path=rel_path,
                    line=node.start_point[0] + 1,
                    column=node.start_point[1] + 1,
                    end_line=node.end_point[0] + 1,
                    end_column=node.end_point[1] + 1,
                    matched_text=parsed.find_node_text(node),
                    language=parsed.language,
                ))

        except Exception as e:
            logger.error(f"Query pattern failed for {rule.id}: {e}")

        return violations

    def _check_simple_pattern(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """
        Check a simple target-based pattern.

        Supports:
        - target: exact function/identifier name
        - target_matches: regex on identifiers
        - value_type: check assigned value type
        """
        violations = []
        pattern = rule.pattern

        for node in parsed.walk():
            matched = False
            match_text = ""

            # Check by target name
            if pattern.target:
                if node.type == "identifier" or node.type == "call":
                    node_text = parsed.find_node_text(node)
                    if pattern.target in node_text:
                        matched = True
                        match_text = node_text

            # Check by target_matches regex
            if pattern.target_matches and not matched:
                if node.type in ("identifier", "assignment"):
                    node_text = parsed.find_node_text(node)
                    try:
                        if re.search(pattern.target_matches, node_text):
                            matched = True
                            match_text = node_text
                    except re.error:
                        pass

            # Check value_type (e.g., float assignments for money)
            if pattern.value_type and matched:
                matched = self._check_value_type(node, parsed, pattern.value_type)

            if matched:
                violations.append(Violation(
                    rule=rule,
                    file_path=rel_path,
                    line=node.start_point[0] + 1,
                    column=node.start_point[1] + 1,
                    end_line=node.end_point[0] + 1,
                    end_column=node.end_point[1] + 1,
                    matched_text=match_text,
                    language=parsed.language,
                ))

        return violations

    def _check_regex_pattern(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """Check a regex pattern against source text."""
        violations = []

        if not rule.pattern.query:
            return violations

        try:
            regex = re.compile(rule.pattern.query, re.MULTILINE)
            for match in regex.finditer(parsed.source_text):
                # Calculate line number
                line_num = parsed.source_text[:match.start()].count("\n") + 1
                col = match.start() - parsed.source_text.rfind("\n", 0, match.start())

                violations.append(Violation(
                    rule=rule,
                    file_path=rel_path,
                    line=line_num,
                    column=col,
                    matched_text=match.group(),
                    language=parsed.language,
                ))
        except re.error as e:
            logger.error(f"Invalid regex in rule {rule.id}: {e}")

        return violations

    def _check_ai_pattern(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """
        Check for AI-generated code patterns.

        These are patterns commonly produced by AI coding tools
        that violate team rules. Examples:
        - float for money (AI loves this)
        - console.log with sensitive data
        - requests without timeout
        - hardcoded credentials
        """
        violations = []
        pattern = rule.pattern

        # Check each AI tool pattern
        for ai_pattern in pattern.ai_tool_patterns:
            try:
                regex = re.compile(ai_pattern, re.MULTILINE)
                for match in regex.finditer(parsed.source_text):
                    line_num = parsed.source_text[:match.start()].count("\n") + 1
                    col = match.start() - parsed.source_text.rfind("\n", 0, match.start())

                    violations.append(Violation(
                        rule=rule,
                        file_path=rel_path,
                        line=line_num,
                        column=col,
                        matched_text=match.group(),
                        language=parsed.language,
                    ))
            except re.error as e:
                logger.error(f"Invalid AI pattern in rule {rule.id}: {e}")

        # Also run the main query/target if present
        if pattern.query:
            violations.extend(
                self._check_query_pattern(parsed, rule, rel_path)
            )
        if pattern.target or pattern.target_matches:
            violations.extend(
                self._check_simple_pattern(parsed, rule, rel_path)
            )

        return violations

    def _check_value_type(
        self,
        node: object,
        parsed: ParsedFile,
        expected_type: str,
    ) -> bool:
        """Check if an assignment uses a specific value type."""
        # Walk to the assignment's value
        if node.type == "assignment":
            for child in node.children:
                if child.type == "float":
                    return expected_type == "float"
                if child.type == "integer":
                    return expected_type == "integer"
                if child.type == "string":
                    return expected_type == "string"
        return False

    def _check_conditions(
        self,
        conditions: list[str],
        node_text: str,
        node: object,
    ) -> bool:
        """
        Evaluate additional conditions on a match.

        Supports simple condition expressions:
        - "not contains(@text, 'timeout=')"
        - "contains(@text, 'eval(')"
        - "length(@text) > 100"
        """
        for condition in conditions:
            condition = condition.strip()

            # "not contains(...)"
            negate = condition.startswith("not ")
            if negate:
                condition = condition[4:].strip()

            result = False

            if condition.startswith("contains("):
                # Extract args
                inner = condition[9:-1]  # Remove "contains(" and ")"
                parts = inner.split(",", 1)
                if len(parts) == 2:
                    target = parts[1].strip().strip("'\"")
                    result = target in node_text

            if negate:
                result = not result

            if not result:
                return False

        return True

    def _discover_files(
        self,
        root: Path,
        exclude_dirs: list[str],
    ) -> list[Path]:
        """Discover all scannable files in a directory."""
        files = []
        exclude_set = set(exclude_dirs)

        for item in root.rglob("*"):
            if item.is_file():
                # Check if any parent directory is excluded
                parts = item.relative_to(root).parts
                if any(part in exclude_set for part in parts[:-1]):
                    continue

                # Check if we support this file type
                if self.parser.detect_language(item):
                    files.append(item)

        return sorted(files)
