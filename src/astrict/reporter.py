"""
Astrict Reporter — Beautiful terminal output with Rich.

Shows violations with full tribal knowledge context:
- Who wrote the rule
- Why it exists
- What incident caused it
- How to fix it
"""

from __future__ import annotations

import json
from typing import Optional

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from .model import (
    Layer,
    Rule,
    ScanResult,
    Severity,
    Violation,
)


class Reporter:
    """Formats and displays scan results."""

    def __init__(self, console: Optional[Console] = None) -> None:
        self.console = console or Console()

    # ------------------------------------------------------------------
    # Rich output (default)
    # ------------------------------------------------------------------

    def print_rich(
        self,
        result: ScanResult,
        show_metadata: bool = True,
        verbose: bool = False,
    ) -> None:
        """Print beautiful Rich terminal output."""
        self.console.print()
        self.console.print(
            f"[bold blue]🛡️  Astrict[/bold blue] — Scanning project...\n"
        )

        if not result.violations:
            self._print_clean_result(result)
            return

        # Group violations by severity
        if result.blocking_violations:
            self._print_violation_group(
                "🚫 BLOCKING VIOLATIONS",
                result.blocking_violations,
                "red",
                show_metadata,
                verbose,
            )

        if result.warning_violations:
            self._print_violation_group(
                "⚠️  WARNINGS",
                result.warning_violations,
                "yellow",
                show_metadata,
                verbose,
            )

        if result.nudge_violations:
            self._print_violation_group(
                "💡 NUDGES",
                result.nudge_violations,
                "blue",
                show_metadata,
                verbose,
            )

        # Summary
        self._print_summary(result)

    def _print_violation_group(
        self,
        title: str,
        violations: list[Violation],
        color: str,
        show_metadata: bool,
        verbose: bool,
    ) -> None:
        """Print a group of violations."""
        self.console.print(f"[bold {color}]{'━' * 55}[/bold {color}]")
        self.console.print(f"[bold {color}]{title} ({len(violations)})[/bold {color}]")
        self.console.print(f"[bold {color}]{'━' * 55}[/bold {color}]")
        self.console.print()

        for v in violations:
            self._print_single_violation(v, color, show_metadata, verbose)

    def _print_single_violation(
        self,
        v: Violation,
        color: str,
        show_metadata: bool,
        verbose: bool,
    ) -> None:
        """Print a single violation with context."""
        # Rule ID and location
        self.console.print(f"  [bold]{v.rule.id}[/bold]")
        self.console.print(f"  [dim]File:[/dim] {v.file_path}:{v.line}")

        # Author (always show for TEAM/GLOBAL)
        if show_metadata and v.rule.provenance.author != "unknown":
            self.console.print(
                f"  [dim]Author:[/dim] [cyan]{v.rule.provenance.author}[/cyan]"
            )

        # Incident link
        if show_metadata and v.rule.provenance.incident:
            self.console.print(
                f"  [dim]Incident:[/dim] [red]{v.rule.provenance.incident}[/red]"
            )

        # Message
        if v.rule.message:
            for line in v.rule.message.strip().split("\n"):
                self.console.print(f"  {line.strip()}")

        # Severity capping notice
        if v.severity_capped:
            self.console.print(
                f"  [dim italic]ℹ️  {v.cap_reason}[/dim italic]"
            )

        # Verbose: show rationale
        if verbose and v.rule.provenance.rationale:
            self.console.print()
            self.console.print(f"  [dim]Why this rule exists:[/dim]")
            for line in v.rule.provenance.rationale.strip().split("\n"):
                self.console.print(f"  [dim]{line.strip()}[/dim]")

        # AI safety rule marker
        if v.rule.is_ai_safety_rule:
            self.console.print(
                f"  [magenta]🤖 AI Code Safety Rule[/magenta] — "
                f"Common in AI-generated code"
            )

        self.console.print()

    def _print_clean_result(self, result: ScanResult) -> None:
        """Print when no violations found."""
        self.console.print(
            Panel(
                f"[green]✓ No violations found![/green]\n\n"
                f"Files scanned: {result.files_scanned}\n"
                f"Rules applied: {result.rules_applied}\n"
                f"Languages: {', '.join(result.languages_detected) or 'none'}\n"
                f"Duration: {result.scan_duration_ms:.0f}ms",
                title="🛡️ Astrict Report",
                border_style="green",
            )
        )

    def _print_summary(self, result: ScanResult) -> None:
        """Print scan summary."""
        summary = result.summary()
        status_color = "red" if result.has_blocking else "green"
        status_icon = "❌" if result.has_blocking else "✅"
        status_text = "FAILED" if result.has_blocking else "PASSED"

        self.console.print(f"[bold {status_color}]{'━' * 55}[/bold {status_color}]")

        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_column("Key", style="dim")
        table.add_column("Value")

        table.add_row("Files scanned", str(summary["files_scanned"]))
        table.add_row("Rules applied", str(summary["rules_applied"]))
        table.add_row("Languages", ", ".join(summary["languages"]) or "none")
        table.add_row("Duration", f"{summary['scan_duration_ms']:.0f}ms")
        table.add_row("", "")
        table.add_row("Blocking", f"[red]{summary['blocking']}[/red]")
        table.add_row("Warnings", f"[yellow]{summary['warnings']}[/yellow]")
        table.add_row("Nudges", f"[blue]{summary['nudges']}[/blue]")

        self.console.print(table)
        self.console.print()
        self.console.print(
            f"  {status_icon} [bold {status_color}]Build {status_text}[/bold {status_color}]"
        )

        if result.has_blocking:
            self.console.print(
                "\n  [dim]Fix blocking violations before merging.[/dim]"
            )
        self.console.print()

    # ------------------------------------------------------------------
    # JSON output
    # ------------------------------------------------------------------

    def print_json(self, result: ScanResult) -> None:
        """Print results as JSON."""
        output = {
            "summary": result.summary(),
            "violations": [
                {
                    "rule_id": v.rule.id,
                    "file": v.file_path,
                    "line": v.line,
                    "column": v.column,
                    "severity": v.effective_severity.name,
                    "layer": v.rule.layer.name,
                    "message": v.rule.message.strip(),
                    "author": v.rule.provenance.author,
                    "incident": v.rule.provenance.incident,
                    "matched_text": v.matched_text,
                    "severity_capped": v.severity_capped,
                    "ai_safety_rule": v.rule.is_ai_safety_rule,
                }
                for v in result.violations
            ],
        }
        print(json.dumps(output, indent=2))

    # ------------------------------------------------------------------
    # GitHub Actions output
    # ------------------------------------------------------------------

    def print_github(self, result: ScanResult) -> None:
        """Print results in GitHub Actions annotation format."""
        for v in result.violations:
            level = "error" if v.is_blocking else "warning"
            msg = v.rule.message.strip().replace("\n", "%0A")
            author = v.rule.provenance.author
            incident = v.rule.provenance.incident

            annotation = (
                f"::{level} file={v.file_path},line={v.line},col={v.column}"
                f"::{v.rule.id}: {msg}"
            )
            if author and author != "unknown":
                annotation += f" (Author: {author})"
            if incident:
                annotation += f" [Incident: {incident}]"

            print(annotation)

        # Summary
        s = result.summary()
        print(f"\n::group::Astrict Summary")
        print(f"Files: {s['files_scanned']} | Rules: {s['rules_applied']}")
        print(f"Blocking: {s['blocking']} | Warnings: {s['warnings']} | Nudges: {s['nudges']}")
        print(f"::endgroup::")

    # ------------------------------------------------------------------
    # Rule detail
    # ------------------------------------------------------------------

    def print_rule_detail(self, rule: Rule) -> None:
        """Print full detail for a single rule."""
        p = rule.provenance

        self.console.print()
        self.console.print(
            Panel(
                f"[bold]{rule.id}[/bold]",
                title="📖 Rule Detail",
                border_style="blue",
            )
        )

        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_column("Key", style="bold dim", width=20)
        table.add_column("Value")

        table.add_row("Layer", f"{rule.layer.name}")
        table.add_row("Severity", f"{rule.severity.name}")
        table.add_row("Author", f"[cyan]{p.author}[/cyan]")
        table.add_row("Created", p.created)
        if p.updated:
            table.add_row("Updated", p.updated)
        if p.incident:
            table.add_row("Incident", f"[red]{p.incident}[/red]")
        if p.decision_pr:
            table.add_row("Decision PR", f"[blue]{p.decision_pr}[/blue]")
        if p.tags:
            table.add_row("Tags", ", ".join(p.tags))
        if p.references:
            table.add_row("References", "\n".join(p.references))
        if rule.is_ai_safety_rule:
            table.add_row("AI Safety", "[magenta]🤖 Yes[/magenta]")

        self.console.print(table)

        if p.rationale:
            self.console.print()
            self.console.print("[bold]Why this rule exists:[/bold]")
            self.console.print(f"  {p.rationale.strip()}")

        if p.previous_violations:
            self.console.print()
            self.console.print("[bold]Previous violations:[/bold]")
            for pv in p.previous_violations:
                self.console.print(f"  • {pv}")

        if rule.message:
            self.console.print()
            self.console.print("[bold]Message shown to developers:[/bold]")
            self.console.print(f"  {rule.message.strip()}")

        self.console.print()
