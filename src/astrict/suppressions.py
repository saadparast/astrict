"""
Expiring, auditable bypasses.

A static analysis tool with no escape hatch gets deleted the first time it
blocks a hotfix. A tool with a silent `# noqa` gets ignored forever. Astrict
takes the middle path: bypasses are structured, attributed and time-boxed.

    # astrict-ignore global.no-float-money expires=2026-12-15 owner=@lead reason="INC-412"

Rules:

* ``expires`` and ``reason`` are mandatory. A bypass nobody has to renew is a
  deleted rule with extra steps.
* GLOBAL rules additionally require ``owner``, so there is always a name
  attached to a waived security or compliance control.
* Once the date passes the comment stops suppressing and CI fails again. No
  cleanup task, no reminder, no drift.
* A malformed bypass never silently suppresses. It reports itself as a
  problem, because "I thought I'd suppressed it" is how outages happen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from .model import Layer, Violation

_DIRECTIVE = re.compile(
    r"astrict-ignore\s+(?P<rule>[\w.\-*]+)"
    r"(?P<rest>(?:\s+\w+=(?:\"[^\"]*\"|'[^']*'|\S+))*)",
)
_KV = re.compile(r"(\w+)=(\"[^\"]*\"|'[^']*'|\S+)")


@dataclass
class Suppression:
    rule_id: str
    line: int
    expires: Optional[date]
    owner: str
    reason: str
    raw: str
    problem: str = ""

    @property
    def valid(self) -> bool:
        return not self.problem

    @property
    def expired(self) -> bool:
        return self.expires is not None and self.expires < date.today()

    @property
    def active(self) -> bool:
        return self.valid and not self.expired

    def matches(self, rule_id: str) -> bool:
        if self.rule_id.endswith("*"):
            return rule_id.startswith(self.rule_id[:-1])
        return self.rule_id == rule_id

    def describe(self) -> str:
        exp = self.expires.isoformat() if self.expires else "never"
        return f"{self.rule_id} (owner {self.owner or 'unassigned'}, expires {exp}): {self.reason}"


def parse_suppressions(source_text: str, layer_of=None) -> list[Suppression]:
    """Extract bypass directives from source text.

    ``layer_of`` maps a rule id to its Layer, so GLOBAL rules can demand an
    owner. When it is None, that extra check is skipped.
    """
    out: list[Suppression] = []
    for idx, line in enumerate(source_text.splitlines(), start=1):
        m = _DIRECTIVE.search(line)
        if not m:
            continue
        kv = {k: v.strip("\"'") for k, v in _KV.findall(m.group("rest") or "")}
        rule_id = m.group("rule")

        problem = ""
        expires: Optional[date] = None
        raw_expires = kv.get("expires", "")
        if not raw_expires:
            problem = "missing expires=YYYY-MM-DD (bypasses must be time-boxed)"
        else:
            try:
                expires = date.fromisoformat(raw_expires)
            except ValueError:
                problem = f"expires={raw_expires!r} is not a YYYY-MM-DD date"

        reason = kv.get("reason", "")
        if not problem and not reason:
            problem = "missing reason=\"...\""

        owner = kv.get("owner", "")
        if not problem and layer_of is not None:
            if layer_of(rule_id) == Layer.GLOBAL and not owner:
                problem = "GLOBAL rules require owner=@handle"

        out.append(
            Suppression(
                rule_id=rule_id,
                line=idx,
                expires=expires,
                owner=owner,
                reason=reason,
                raw=line.strip(),
                problem=problem,
            )
        )
    return out


def apply_suppressions(
    violations: list[Violation],
    suppressions: list[Suppression],
) -> tuple[list[Violation], list[Violation]]:
    """Split violations into (still_reported, suppressed).

    A bypass covers the line it sits on and the following line, so both of
    these work::

        price = 10.99  # astrict-ignore global.no-float-money expires=... reason="x"

        # astrict-ignore global.no-float-money expires=... reason="x"
        price = 10.99
    """
    active = [s for s in suppressions if s.active]
    if not active:
        return violations, []

    kept: list[Violation] = []
    suppressed: list[Violation] = []
    for v in violations:
        hit = next(
            (
                s
                for s in active
                if s.matches(v.rule.id) and s.line in (v.line, v.line - 1)
            ),
            None,
        )
        if hit is not None:
            v.suppressed_by = hit.describe()
            suppressed.append(v)
        else:
            kept.append(v)
    return kept, suppressed
