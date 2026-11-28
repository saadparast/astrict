"""
SARIF v2.1.0 output.

SARIF is how findings get into GitHub's Security tab, Azure DevOps, and most
IDE problem panels without writing a line of UI. For a solo-maintained tool
this is the single highest-leverage integration: one output format replaces a
dashboard you would otherwise have to build and host.

The tribal-knowledge payload survives the trip. `help.markdown` carries the
author, the incident and the rationale, so the thing that makes Astrict
different is what a reviewer actually reads in the GitHub UI.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .__version__ import __version__
from .model import ScanResult, Severity

# SARIF has three levels; Astrict has three severities. NUDGE maps to note.
_LEVEL = {
    Severity.BLOCK: "error",
    Severity.WARN: "warning",
    Severity.NUDGE: "note",
}


def build_sarif(result: ScanResult, project_root: Path | str = ".") -> dict[str, Any]:
    rules_seen: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    for v in result.violations:
        rule = v.rule
        p = rule.provenance

        if rule.id not in rules_seen:
            help_lines = []
            if p.rationale:
                help_lines.append(p.rationale.strip())
            help_lines.append(f"**Rule author:** {p.author}")
            if p.created:
                help_lines.append(f"**Created:** {p.created}")
            if p.incident:
                help_lines.append(f"**Originating incident:** {p.incident}")
            if p.decision_pr:
                help_lines.append(f"**Decision:** {p.decision_pr}")
            if rule.fix:
                help_lines.append(f"**Correct form:**\n```\n{rule.fix.strip()}\n```")
            if p.references:
                help_lines.append(
                    "**References:**\n" + "\n".join(f"- {r}" for r in p.references)
                )

            short = (rule.description or rule.message or rule.id).strip().splitlines()[0]
            rules_seen[rule.id] = {
                "id": rule.id,
                "name": rule.id.replace(".", "_"),
                "shortDescription": {"text": short[:200]},
                "fullDescription": {"text": (rule.message or short).strip()[:1000]},
                "help": {
                    "text": (p.rationale or short).strip()[:1000],
                    "markdown": "\n\n".join(help_lines),
                },
                "defaultConfiguration": {
                    "level": _LEVEL.get(rule.severity, "warning")
                },
                "properties": {
                    "tags": [rule.layer.name.lower(), *list(p.tags)],
                    "astrict-layer": rule.layer.name,
                    "astrict-author": p.author,
                    "astrict-incident": p.incident,
                    "precision": "high" if rule.pattern.type.value == "ast" else "medium",
                },
            }

        message = (rule.message or rule.description or rule.id).strip()
        if v.note:
            message = f"{message}\n\nDetected: {v.note}"
        if v.severity_capped:
            message = f"{message}\n\n{v.cap_reason}"

        results.append(
            {
                "ruleId": rule.id,
                "level": _LEVEL.get(v.effective_severity, "warning"),
                "message": {"text": message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {
                                "uri": str(v.file_path).replace("\\", "/"),
                                "uriBaseId": "%SRCROOT%",
                            },
                            "region": {
                                "startLine": max(1, v.line),
                                "startColumn": max(1, v.column or 1),
                                **(
                                    {"endLine": v.end_line}
                                    if v.end_line and v.end_line >= v.line
                                    else {}
                                ),
                                **({"snippet": {"text": v.matched_text}} if v.matched_text else {}),
                            },
                        }
                    }
                ],
                "partialFingerprints": {
                    # Stable across line moves so GitHub does not re-raise a
                    # finding every time someone adds an import.
                    "astrictRuleCode/v1": f"{rule.id}:{v.matched_text.strip()[:80]}"
                },
            }
        )

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Astrict",
                        "version": __version__,
                        "informationUri": "https://github.com/saadparast/astrict",
                        "rules": list(rules_seen.values()),
                    }
                },
                "originalUriBaseIds": {
                    "%SRCROOT%": {"uri": Path(project_root).resolve().as_uri() + "/"}
                },
                "results": results,
                "invocations": [
                    {
                        "executionSuccessful": True,
                        "properties": {
                            "filesScanned": result.files_scanned,
                            "rulesApplied": result.rules_applied,
                            "durationMs": round(result.scan_duration_ms, 2),
                        },
                    }
                ],
            }
        ],
    }


def print_sarif(result: ScanResult, project_root: Path | str = ".") -> None:
    print(json.dumps(build_sarif(result, project_root), indent=2))
