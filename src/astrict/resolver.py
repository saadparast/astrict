"""
Astrict Resolver — Hierarchical rule resolution.

Implements the core authority model:
  GLOBAL > TEAM > PERSONAL
  BLOCK  > WARN > NUDGE

When rules conflict, higher authority always wins.
Severity is capped by language capability.
Provenance is preserved through resolution.
"""

from __future__ import annotations

import logging
from typing import Optional

from .model import (
    Layer,
    Rule,
    Severity,
    Violation,
)
from .capabilities import resolve_severity

logger = logging.getLogger(__name__)


class HierarchyResolver:
    """
    Resolves rule conflicts using the authority hierarchy.

    Rules from higher layers override lower layers.
    Within the same layer, higher severity wins.
    Language capability can cap effective severity.
    """

    def resolve_rules(self, rules: list[Rule]) -> list[Rule]:
        """
        Resolve a list of potentially conflicting rules.

        Returns the effective set of rules after hierarchy resolution.
        Rules are sorted by authority (GLOBAL first, then TEAM, then PERSONAL).
        """
        if not rules:
            return []

        # Group by rule ID prefix (e.g., "no-eval" in "global.no-eval" and "team.no-eval")
        groups: dict[str, list[Rule]] = {}
        for rule in rules:
            # Extract the base rule name (after the layer prefix)
            parts = rule.id.split(".", 1)
            base_name = parts[1] if len(parts) > 1 else rule.id
            groups.setdefault(base_name, []).append(rule)

        resolved: list[Rule] = []
        for base_name, group in groups.items():
            if len(group) == 1:
                resolved.append(group[0])
            else:
                # Multiple rules with same base name — highest authority wins
                winner = self._resolve_conflict(group)
                resolved.append(winner)
                logger.debug(
                    f"Resolved conflict for '{base_name}': "
                    f"{winner.layer.name}.{base_name} wins "
                    f"(authority: {winner.layer.name}, severity: {winner.severity.name})"
                )

        # Sort: GLOBAL first, then TEAM, then PERSONAL
        resolved.sort(key=lambda r: (-r.layer.value, -r.severity.value))
        return resolved

    def _resolve_conflict(self, rules: list[Rule]) -> Rule:
        """
        Resolve a conflict between rules targeting the same thing.

        Priority:
        1. Higher layer wins (GLOBAL > TEAM > PERSONAL)
        2. If same layer, higher severity wins (BLOCK > WARN > NUDGE)
        3. If still tied, most recently updated wins
        """
        return max(
            rules,
            key=lambda r: (
                r.layer.value,
                r.severity.value,
                r.provenance.updated or r.provenance.created,
            ),
        )

    def resolve_violations(
        self,
        violations: list[Violation],
    ) -> list[Violation]:
        """
        Resolve violations — remove duplicates, keep highest severity.

        If multiple rules flag the same location, keep the most
        authoritative violation.
        """
        if not violations:
            return []

        # Group by file + line
        groups: dict[tuple[str, int], list[Violation]] = {}
        for v in violations:
            key = (v.file_path, v.line)
            groups.setdefault(key, []).append(v)

        resolved: list[Violation] = []
        for key, group in groups.items():
            if len(group) == 1:
                resolved.append(group[0])
            else:
                # Keep the highest severity violation at each location
                winner = max(
                    group,
                    key=lambda v: (
                        v.rule.layer.value,
                        v.effective_severity.value,
                    ),
                )
                resolved.append(winner)

        # Sort by file, then line
        resolved.sort(key=lambda v: (v.file_path, v.line))
        return resolved

    def filter_by_layer(
        self,
        rules: list[Rule],
        min_layer: Layer = Layer.PERSONAL,
        max_layer: Layer = Layer.GLOBAL,
    ) -> list[Rule]:
        """Filter rules by authority layer range."""
        return [
            r for r in rules
            if min_layer.value <= r.layer.value <= max_layer.value
        ]

    def filter_enabled(self, rules: list[Rule]) -> list[Rule]:
        """Filter to only enabled rules."""
        return [r for r in rules if r.enabled]
