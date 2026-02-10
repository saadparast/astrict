"""
Astrict CLI — The command-line interface.

Commands:
  astrict scan     — Scan a project for violations
  astrict init     — Initialize .astrict/ in a project
  astrict explain  — Show full context for a rule
  astrict validate — Validate rule files
  astrict audit    — Generate compliance report
  astrict langs    — Show supported languages
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.logging import RichHandler

from __version__ import __version__
from engine import Engine
from model import Layer, ScanResult
from loader import RuleLoader, RuleValidator
from reporter import Reporter
from init_command import init_project

# Setup
app = typer.Typer(
    name="astrict",
    help=(
        "🛡️  Astrict — Hierarchical Static Analysis Engine\n\n"
        "Captures tribal knowledge, enforces business logic, and prevents "
        "AI-generated code violations using AST analysis.\n\n"
        "Your team's memory, automated."
    ),
    no_args_is_help=True,
    rich_markup_mode="rich",
)
console = Console()


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_time=False, show_path=False)],
    )


# ---------------------------------------------------------------------------
# SCAN command
# ---------------------------------------------------------------------------

@app.command()
def scan(
    path: str = typer.Argument(
        ".",
        help="Project directory to scan",
    ),
    rules_dir: Optional[str] = typer.Option(
        None, "--rules", "-r",
        help="Path to rules directory (default: .astrict/)",
    ),
    format: str = typer.Option(
        "rich", "--format", "-f",
        help="Output format: rich, json, github",
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v",
        help="Show detailed output with rule metadata",
    ),
    show_metadata: bool = typer.Option(
        True, "--metadata/--no-metadata",
        help="Show rule author, incident, and rationale",
    ),
    layer: Optional[str] = typer.Option(
        None, "--layer", "-l",
        help="Filter by layer: global, team, personal",
    ),
    fail_on_warn: bool = typer.Option(
        False, "--fail-on-warn",
        help="Also fail on warnings (not just blocks)",
    ),
) -> None:
    """🔍 Scan a project for rule violations."""
    _setup_logging(verbose)

    project_path = Path(path).resolve()
    if not project_path.exists():
        console.print(f"[red]Error:[/red] Path not found: {project_path}")
        raise typer.Exit(1)

    # Load rules
    loader = RuleLoader()
    if rules_dir:
        rules = loader.load_directory(rules_dir)
    else:
        rules = loader.load_project(project_path)

    if not rules:
        console.print(
            "[yellow]No rules found.[/yellow] "
            "Run [bold]astrict init[/bold] to create a .astrict/ directory."
        )
        raise typer.Exit(0)

    # Filter by layer if specified
    if layer:
        try:
            target_layer = Layer[layer.upper()]
            rules = [r for r in rules if r.layer == target_layer]
        except KeyError:
            console.print(f"[red]Unknown layer:[/red] {layer}")
            raise typer.Exit(1)

    # Run scan
    engine = Engine()
    result = engine.scan_project(project_path, rules)

    # Output
    reporter = Reporter(console=console)

    if format == "json":
        reporter.print_json(result)
    elif format == "github":
        reporter.print_github(result)
    else:
        reporter.print_rich(result, show_metadata=show_metadata, verbose=verbose)

    # Exit code
    if result.has_blocking:
        raise typer.Exit(1)
    elif fail_on_warn and result.warning_violations:
        raise typer.Exit(1)
    else:
        raise typer.Exit(0)


# ---------------------------------------------------------------------------
# INIT command
# ---------------------------------------------------------------------------

@app.command()
def init(
    path: str = typer.Argument(".", help="Project directory"),
    force: bool = typer.Option(
        False, "--force",
        help="Overwrite existing .astrict/ directory",
    ),
) -> None:
    """📁 Initialize Astrict in a project (creates .astrict/ directory)."""
    init_project(Path(path).resolve(), force=force, console=console)


# ---------------------------------------------------------------------------
# EXPLAIN command
# ---------------------------------------------------------------------------

@app.command()
def explain(
    rule_id: str = typer.Argument(help="Rule ID to explain (e.g., team.no-eval)"),
    path: str = typer.Option(".", help="Project directory"),
) -> None:
    """📖 Show full context for a rule (author, rationale, incident)."""
    project_path = Path(path).resolve()
    loader = RuleLoader()
    rules = loader.load_project(project_path)

    target = None
    for rule in rules:
        if rule.id == rule_id:
            target = rule
            break

    if not target:
        console.print(f"[red]Rule not found:[/red] {rule_id}")
        raise typer.Exit(1)

    reporter = Reporter(console=console)
    reporter.print_rule_detail(target)


# ---------------------------------------------------------------------------
# VALIDATE command
# ---------------------------------------------------------------------------

@app.command()
def validate(
    path: str = typer.Argument(".", help="Project directory"),
) -> None:
    """✅ Validate rule files for correctness."""
    project_path = Path(path).resolve()
    loader = RuleLoader()
    rules = loader.load_project(project_path)

    if not rules:
        console.print("[yellow]No rules to validate.[/yellow]")
        raise typer.Exit(0)

    validator = RuleValidator()
    issues = validator.validate_all(rules)

    if not issues:
        console.print(
            f"[green]✓[/green] All {len(rules)} rules are valid!"
        )
        raise typer.Exit(0)

    console.print(f"[yellow]Found issues in {len(issues)} rules:[/yellow]\n")
    for rule_id, rule_issues in issues.items():
        console.print(f"  [bold]{rule_id}[/bold]")
        for issue in rule_issues:
            console.print(f"    [yellow]⚠[/yellow] {issue}")
        console.print()

    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# AUDIT command
# ---------------------------------------------------------------------------

@app.command()
def audit(
    path: str = typer.Argument(".", help="Project directory"),
    output: str = typer.Option(
        "astrict-report.json", "--output", "-o",
        help="Output file path",
    ),
) -> None:
    """📊 Generate an audit/compliance report."""
    project_path = Path(path).resolve()

    loader = RuleLoader()
    rules = loader.load_project(project_path)

    engine = Engine()
    result = engine.scan_project(project_path, rules)

    # Build report
    report = {
        "astrict_version": __version__,
        "project": str(project_path),
        "summary": result.summary(),
        "violations": [
            {
                "rule_id": v.rule.id,
                "file": v.file_path,
                "line": v.line,
                "column": v.column,
                "severity": v.effective_severity.name,
                "layer": v.rule.layer.name,
                "message": v.rule.message,
                "author": v.rule.provenance.author,
                "rationale": v.rule.provenance.rationale,
                "incident": v.rule.provenance.incident,
                "decision_pr": v.rule.provenance.decision_pr,
                "matched_text": v.matched_text,
                "severity_capped": v.severity_capped,
                "cap_reason": v.cap_reason,
            }
            for v in result.violations
        ],
        "rules": [
            {
                "id": r.id,
                "layer": r.layer.name,
                "severity": r.severity.name,
                "author": r.provenance.author,
                "description": r.description,
            }
            for r in rules
        ],
    }

    output_path = Path(output)
    output_path.write_text(json.dumps(report, indent=2))
    console.print(f"[green]✓[/green] Report saved to: {output_path}")


# ---------------------------------------------------------------------------
# LANGS command
# ---------------------------------------------------------------------------

@app.command()
def langs() -> None:
    """🌐 Show supported languages and their capabilities."""
    from capabilities import get_supported_languages
    from rich.table import Table

    langs = get_supported_languages()
    table = Table(title="🌐 Astrict Language Support")
    table.add_column("Language", style="bold")
    table.add_column("Capability")
    table.add_column("Max Severity")
    table.add_column("Can Block?")

    for lang, info in langs.items():
        can_block = "[green]✓ Yes[/green]" if info["can_block"] else "[yellow]✗ No[/yellow]"
        table.add_row(lang, info["capability"], info["max_severity"], can_block)

    console.print(table)
    console.print(
        "\n[dim]Capability determines the maximum enforceable severity.\n"
        "Languages with PARTIAL/BASIC support have capped severity\n"
        "because AST detection confidence is lower.[/dim]"
    )


# ---------------------------------------------------------------------------
# VERSION callback
# ---------------------------------------------------------------------------

@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", "-V",
        help="Show Astrict version",
    ),
) -> None:
    """🛡️ Astrict — Your team's memory, automated."""
    if version:
        console.print(f"Astrict v{__version__}")
        raise typer.Exit(0)


if __name__ == "__main__":
    app()
