"""
Astrict Engine — Rule execution and violation detection.

The engine takes parsed files and rules, runs detection,
and produces violations with full provenance context.
"""

from __future__ import annotations

import logging
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .model import (
    LANGUAGE_EXTENSION,
    Layer,
    PatternType,
    Rule,
    RulePattern,
    ScanResult,
    Severity,
    Violation,
)
from .ast_rules import run_handler
from .parser import GrammarUnavailable, ParsedFile, get_parser
from .resolver import HierarchyResolver
from .suppressions import apply_suppressions, parse_suppressions

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1024)
def _glob_regex(pattern: str) -> re.Pattern:
    """Compile a glob to a regex with correct `**` semantics.

    `fnmatch` expands every `*` to `.*`, so `**/*.py` becomes a pattern that
    *requires* a slash — meaning a rule scoped `["**/*.py"]` silently skipped
    every file at the repo root. That is the worst class of linter bug: it
    reports success. Here `**/` matches zero or more directories, as it does
    in git, ripgrep and every other tool a developer has used.
    """
    i = 0
    out = ["(?s:"]
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:[^/]+/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            close = pattern.find("]", i)
            if close == -1:
                out.append(re.escape(ch))
                i += 1
            else:
                out.append(pattern[i : close + 1])
                i = close + 1
        else:
            out.append(re.escape(ch))
            i += 1
    out.append(r")\Z")
    return re.compile("".join(out))


def glob_match(path: str, pattern: str) -> bool:
    """True when `path` matches a gitignore-style glob."""
    path = path.replace("\\", "/")
    if _glob_regex(pattern).match(path):
        return True
    # A bare `*.py` should also match `src/a.py`, matching linter convention.
    if "/" not in pattern and not pattern.startswith("**"):
        return bool(_glob_regex("**/" + pattern).match(path))
    return False


class Engine:
    """
    The Astrict analysis engine.

    Scans source files against rules and produces violations
    with full tribal knowledge context.
    """

    def __init__(self) -> None:
        self.parser = get_parser()
        self.resolver = HierarchyResolver()
        # Surfaced to the reporter so a broken environment is never mistaken
        # for a clean codebase.
        self.errors: list[str] = []
        self.suppressed: list[Violation] = []
        self.bad_suppressions: list[tuple[str, object]] = []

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
        try:
            parsed = self.parser.parse_file(file_path)
        except GrammarUnavailable as exc:
            # Loud, not silent: the 2.0.0 build swallowed this and reported a
            # clean scan for every file in the repo.
            self.errors.append(f"{file_path}: {exc}")
            return []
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
        violations = self.resolver.resolve_violations(violations)

        # Expiring, auditable bypasses
        layer_index = {r.id: r.layer for r in resolved_rules}
        sups = parse_suppressions(
            parsed.source_text, layer_of=lambda rid: layer_index.get(rid)
        )
        for s in sups:
            if not s.valid:
                self.bad_suppressions.append((rel_path, s))
        violations, suppressed = apply_suppressions(violations, sups)
        self.suppressed.extend(suppressed)
        return violations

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

        ignores = self._load_ignores(project_root)
        if ignores:
            all_files = [
                f for f in all_files
                if not self._is_ignored(str(Path(f).relative_to(project_root)), ignores)
            ]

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

    def scan_paths(
        self,
        paths: list[str | Path],
        rules: list[Rule],
        project_root: Optional[Path] = None,
    ) -> ScanResult:
        """Scan an explicit set of files — powers `--file` and `--diff`.

        This is the hot path for editor and agent hooks, so it never walks the
        tree.
        """
        start = time.time()
        violations: list[Violation] = []
        languages: set[str] = set()
        scanned = 0
        ignores = self._load_ignores(project_root) if project_root else []

        for p in paths:
            path = Path(p)
            if not path.is_file():
                continue
            if ignores and project_root:
                try:
                    rel = str(path.resolve().relative_to(Path(project_root).resolve()))
                except (ValueError, OSError):
                    rel = str(path)
                if self._is_ignored(rel, ignores):
                    continue
            lang = self.parser.detect_language(path)
            if not lang:
                continue
            languages.add(lang)
            violations.extend(self.scan_file(path, rules, project_root))
            scanned += 1

        return ScanResult(
            violations=violations,
            files_scanned=scanned,
            rules_applied=len(rules),
            scan_duration_ms=(time.time() - start) * 1000,
            languages_detected=sorted(languages),
        )

    def scan_snippet(
        self,
        source: str,
        rules: list[Rule],
        language: str = "python",
        virtual_path: str = "",
    ) -> ScanResult:
        """Scan in-memory code without touching disk.

        This is what lets an agent validate code *before* writing it, which is
        the cheapest possible place to catch a violation.
        """
        start = time.time()
        if not virtual_path:
            # Path-scoped rules are matched against this name, so a snippet
            # needs a plausible filename or every `**/*.py` rule is skipped.
            ext = LANGUAGE_EXTENSION.get(language, ".txt")
            virtual_path = f"snippet{ext}"
        try:
            parsed = self.parser.parse_source(source, language, path=Path(virtual_path))
        except GrammarUnavailable as exc:
            self.errors.append(str(exc))
            return ScanResult(rules_applied=len(rules))

        applicable = self._filter_rules_for_file(rules, virtual_path, language)
        resolved = self.resolver.filter_enabled(self.resolver.resolve_rules(applicable))

        violations: list[Violation] = []
        for rule in resolved:
            try:
                violations.extend(self._check_rule(parsed, rule, virtual_path))
            except Exception as exc:
                logger.error("Rule %s failed on snippet: %s", rule.id, exc)

        violations = self.resolver.resolve_violations(violations)
        layer_index = {r.id: r.layer for r in resolved}
        sups = parse_suppressions(
            parsed.source_text, layer_of=lambda rid: layer_index.get(rid)
        )
        violations, suppressed = apply_suppressions(violations, sups)
        self.suppressed.extend(suppressed)

        return ScanResult(
            violations=violations,
            files_scanned=1,
            rules_applied=len(resolved),
            scan_duration_ms=(time.time() - start) * 1000,
            languages_detected=[language],
        )

    def _load_ignores(self, project_root: Path) -> list[str]:
        """Read `.astrict/ignore` — one glob per line, `#` for comments.

        Every linter needs this. Without it, the first thing a new user hits is
        their own test fixtures and vendored code failing the build, and the
        fastest way out is to stop running the tool.
        """
        path = project_root / ".astrict" / "ignore"
        if not path.is_file():
            return []
        out = []
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(line)
        return out

    def _is_ignored(self, rel_path: str, ignores: list[str]) -> bool:
        norm = rel_path.replace("\\", "/").lstrip("./")
        return any(glob_match(norm, pat) for pat in ignores)

    def _filter_rules_for_file(
        self,
        rules: list[Rule],
        rel_path: str,
        language: str,
    ) -> list[Rule]:
        """Filter rules that apply to a specific file."""
        applicable = []
        norm = rel_path.replace("\\", "/").lstrip("./")
        for rule in rules:
            # Check language filter
            if rule.scope.languages and language not in rule.scope.languages:
                continue

            # Check include patterns
            if rule.scope.include and rule.scope.include != ["**/*"]:
                if not any(glob_match(norm, pat) for pat in rule.scope.include):
                    continue

            # Check exclude patterns
            if rule.scope.exclude:
                if any(glob_match(norm, pat) for pat in rule.scope.exclude):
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

        # Structural handlers need a clean parse. Agents save half-written
        # files constantly; guessing on a broken tree is how false positives
        # get into someone's commit hook.
        structural = pattern.type in (PatternType.AST, PatternType.QUERY, PatternType.SIMPLE)
        if structural and parsed.has_errors:
            return []

        if pattern.type == PatternType.AST:
            return self._check_ast_pattern(parsed, rule, rel_path)
        elif pattern.type == PatternType.QUERY:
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

    def _check_ast_pattern(
        self,
        parsed: ParsedFile,
        rule: Rule,
        rel_path: str,
    ) -> list[Violation]:
        """Run a structural AST handler — the preferred detection path."""
        try:
            matches = run_handler(rule.pattern.handler, parsed, rule.pattern.args)
        except KeyError as exc:
            self.errors.append(f"{rule.id}: {exc}")
            return []
        except Exception as exc:  # a bad handler must not kill the whole scan
            logger.error("Handler %s failed on %s: %s", rule.pattern.handler, rel_path, exc)
            self.errors.append(f"{rule.id} failed on {rel_path}: {exc}")
            return []

        return [
            Violation(
                rule=rule,
                file_path=rel_path,
                line=m.line,
                column=m.column,
                end_line=m.end_line,
                end_column=m.end_column,
                matched_text=m.text,
                language=parsed.language,
                note=m.note,
            )
            for m in matches
        ]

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
