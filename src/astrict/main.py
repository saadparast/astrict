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
from rich import box
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from .__version__ import __version__
from .engine import Engine
from .model import Layer, ScanResult
from .loader import RuleLoader, RuleValidator
from .reporter import Reporter
from .init_command import init_project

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
        help="Output format: rich, json, github, agent, sarif",
    ),
    file: Optional[list[str]] = typer.Option(
        None, "--file",
        help="Scan only these files (repeatable). Used by editor and agent hooks.",
    ),
    diff: bool = typer.Option(
        False, "--diff",
        help="Scan only files changed vs --base (plus untracked files).",
    ),
    base: str = typer.Option(
        "HEAD", "--base",
        help="Git ref for --diff.",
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
        # "No rules configured" and "every rule file is broken" look identical
        # from here but mean opposite things. The first is a new project; the
        # second is a policy file that silently stopped being enforced, and it
        # must never exit 0.
        if loader.load_errors:
            console.print(
                f"[bold red]✗ No rules could be loaded: "
                f"{len(loader.load_errors)} rule file(s) failed to parse.[/bold red]"
            )
            for bad_path, msg in loader.load_errors:
                console.print(f"  [red]•[/red] {bad_path}")
                console.print(f"    {msg.splitlines()[0]}")
            console.print(
                "\n[yellow]Nothing was checked. Fix the rule file(s) above — "
                "`astrict validate` shows more detail.[/yellow]"
            )
            raise typer.Exit(2)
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

    # Run scan — explicit file lists and diffs skip the tree walk entirely.
    engine = Engine()
    if file:
        result = engine.scan_paths([Path(f) for f in file], rules, project_root=project_path)
    elif diff:
        from .mcp_server import changed_files

        targets = changed_files(project_path, base)
        if not targets:
            console.print(f"[dim]No changed files vs {base}.[/dim]")
            raise typer.Exit(0)
        result = engine.scan_paths(targets, rules, project_root=project_path)
    else:
        result = engine.scan_project(project_path, rules)

    # Diagnostics must never contaminate a machine-readable stream — a single
    # stray line makes `--format json` or `--format sarif` unparseable, which
    # is how a CI integration silently stops working.
    diag = console if format in ("rich", "agent") else Console(stderr=True)

    # A broken analysis environment must never read as a clean codebase.
    if engine.errors:
        diag.print("[yellow]Astrict could not analyse everything:[/yellow]")
        for err in engine.errors[:10]:
            diag.print(f"  [yellow]•[/yellow] {err}")

    # Malformed bypasses are reported, never silently honoured.
    for rel, sup in engine.bad_suppressions:
        diag.print(f"[yellow]ignored bypass[/yellow] {rel}:{sup.line} — {sup.problem}")

    reporter = Reporter(console=console)

    if format == "json":
        reporter.print_json(result)
    elif format == "github":
        reporter.print_github(result)
    elif format == "sarif":
        from .sarif import print_sarif

        print_sarif(result, project_path)
    elif format == "agent":
        from .mcp_server import Workspace, render_for_agent

        print(render_for_agent(result, Workspace(project_path), "Astrict scan"))
    else:
        reporter.print_rich(result, show_metadata=show_metadata, verbose=verbose)

    # A rule file that failed to parse is never "no violations found". The
    # rules that file held were not applied, so the scan proves nothing about
    # them — reporting PASS would be a lie, and a dangerous one when the file
    # is global.yaml.
    if loader.load_errors:
        diag.print(
            f"\n[bold red]✗ {len(loader.load_errors)} rule file(s) could not be "
            f"parsed and were NOT applied:[/bold red]"
        )
        for bad_path, msg in loader.load_errors:
            diag.print(f"  [red]•[/red] {bad_path}")
            diag.print(f"    {msg.splitlines()[0]}")
        diag.print(
            "[yellow]This scan did not check the rules in those files. "
            "Fix them, or run `astrict validate` for detail.[/yellow]"
        )

    # Exit code. An unparseable rule file fails the run: CI must not go green
    # on a scan that silently skipped a whole policy file.
    if loader.load_errors:
        raise typer.Exit(2)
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
    pack: Optional[str] = typer.Option(
        None, "--pack",
        help="Extra rule pack to fold into global.yaml: fintech",
    ),
) -> None:
    """📁 Initialize Astrict in a project (creates .astrict/ directory)."""
    init_project(
        Path(path).resolve(),
        force=force,
        console=console,
        pack=pack,
    )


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
    from .capabilities import get_supported_languages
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

@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False, "--version", "-V",
        help="Show Astrict version",
    ),
) -> None:
    """🛡️ Astrict — Your team's memory, automated."""
    if version:
        console.print(f"Astrict v{__version__}")
        raise typer.Exit(0)
    # `astrict` with no arguments should print help, not an error.
    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())
        raise typer.Exit(0)


if __name__ == "__main__":
    app()


# ---------------------------------------------------------------------------
# MCP command — universal agent interface
# ---------------------------------------------------------------------------

@app.command()
def mcp(
    root: Optional[str] = typer.Option(
        None, "--root",
        help="Project root. Defaults to the nearest ancestor containing .astrict/",
    ),
) -> None:
    """Run the local MCP server over stdio (Claude Code, Cursor, Windsurf, Cline, Codex).

    Nothing leaves the machine: no network, no telemetry. Register it with
    'astrict agent install', or point any MCP client at 'astrict mcp'.
    """
    from .mcp_server import main as mcp_main

    raise typer.Exit(mcp_main(root))


# ---------------------------------------------------------------------------
# Hook commands — deterministic enforcement
# ---------------------------------------------------------------------------

hook_app = typer.Typer(help="Agent lifecycle hooks (read their payload on stdin).")
app.add_typer(hook_app, name="hook")


@hook_app.command("pre-edit")
def hook_pre_edit_cmd() -> None:
    """Tamper guard: refuse edits to .astrict/global.yaml and global.lock."""
    from .hooks import hook_pre_edit

    raise typer.Exit(hook_pre_edit())


@hook_app.command("post-edit")
def hook_post_edit_cmd(
    fail_on: str = typer.Option("BLOCK", "--fail-on", help="BLOCK | WARN | NUDGE"),
) -> None:
    """Scan what the agent just wrote and feed violations back for self-correction."""
    from .hooks import hook_post_edit

    raise typer.Exit(hook_post_edit(fail_on))


@hook_app.command("on-stop")
def hook_on_stop_cmd(
    fail_on: str = typer.Option("BLOCK", "--fail-on", help="BLOCK | WARN | NUDGE"),
) -> None:
    """Hard gate: refuse to let the turn end while violations remain."""
    from .hooks import hook_on_stop

    raise typer.Exit(hook_on_stop(fail_on))


# ---------------------------------------------------------------------------
# Agent install
# ---------------------------------------------------------------------------

agent_app = typer.Typer(help="Wire Astrict into AI coding agents.")
app.add_typer(agent_app, name="agent")


@agent_app.command("install")
def agent_install(
    path: str = typer.Argument(".", help="Project directory"),
    claude: bool = typer.Option(True, "--claude/--no-claude", help="Claude Code hooks"),
    cursor: bool = typer.Option(False, "--cursor/--no-cursor", help="Cursor hooks"),
    mcp_server: bool = typer.Option(True, "--mcp/--no-mcp", help="Register the MCP server"),
    all_agents: bool = typer.Option(False, "--all", help="Everything: Claude Code, Cursor, MCP"),
) -> None:
    """Install hooks and register the MCP server. Idempotent and merge-safe."""
    from .hooks import install

    root = Path(path).resolve()
    if all_agents:
        claude = cursor = mcp_server = True

    notes = install(root, claude=claude, cursor=cursor, mcp=mcp_server)
    console.print("[bold green]Astrict wired into your agents.[/bold green]\n")
    for note in notes:
        console.print(f"  [green]•[/green] {note}")

    console.print("\n[bold]What this does[/bold]")
    if claude:
        console.print("  PreToolUse   blocks edits to .astrict/global.yaml")
        console.print("  PostToolUse  scans each edited file, feeds violations back")
        console.print("  Stop         refuses to end the turn with BLOCK violations open")
    if mcp_server:
        console.print("  MCP          6 tools, including a pre-flight constraints briefing")
    console.print(
        "\n[dim]Restart your agent session so it picks up the new configuration.[/dim]"
    )


@agent_app.command("status")
def agent_status(path: str = typer.Argument(".", help="Project directory")) -> None:
    """Show which agent integrations are currently wired up."""
    import json as _json

    root = Path(path).resolve()
    checks = [
        (".claude/settings.json", "Claude Code hooks", "astrict hook"),
        (".mcp.json", "MCP server", "astrict"),
        (".cursor/hooks.json", "Cursor hooks", "astrict hook"),
    ]
    table = Table(title="Astrict agent integration", box=box.SIMPLE)
    table.add_column("Integration")
    table.add_column("File")
    table.add_column("Status")
    for rel, label, needle in checks:
        p = root / rel
        if not p.exists():
            status = "[dim]not installed[/dim]"
        else:
            try:
                status = (
                    "[green]active[/green]"
                    if needle in _json.dumps(_json.loads(p.read_text() or "{}"))
                    else "[yellow]file exists, astrict not wired[/yellow]"
                )
            except Exception:
                status = "[red]unreadable[/red]"
        table.add_row(label, rel, status)
    console.print(table)


# ---------------------------------------------------------------------------
# Rule self-test
# ---------------------------------------------------------------------------

@app.command("test")
def test_rules(
    path: str = typer.Argument(".", help="Project directory"),
    rule_id: Optional[str] = typer.Option(None, "--rule", help="Test one rule only"),
) -> None:
    """Verify rules against their own pass/fail snippets.

    A rule without test cases is a guess. This is what stops a rule like the
    old timeout regex — which matched every call, compliant ones included —
    from reaching anyone's CI.
    """
    loader = RuleLoader()
    root = Path(path).resolve()
    rules = loader.load_project(root)
    if rule_id:
        rules = [r for r in rules if r.id == rule_id]
    if not rules:
        console.print("[yellow]No rules to test.[/yellow]")
        raise typer.Exit(0)

    engine = Engine()
    tested = passed = failed = 0
    untested: list[str] = []
    failures: list[str] = []

    for rule in rules:
        cases = rule.test_cases or {}
        good = cases.get("pass") or []
        bad = cases.get("fail") or []
        if not good and not bad:
            untested.append(rule.id)
            continue
        tested += 1
        language = (rule.scope.languages or ["python"])[0]

        for snippet in bad:
            res = engine.scan_snippet(snippet, [rule], language=language)
            if res.violations:
                passed += 1
            else:
                failed += 1
                failures.append(f"{rule.id}: expected a violation, got none for:\n    {snippet.strip()[:120]}")

        for snippet in good:
            res = engine.scan_snippet(snippet, [rule], language=language)
            if not res.violations:
                passed += 1
            else:
                failed += 1
                failures.append(
                    f"{rule.id}: FALSE POSITIVE on compliant code:\n    {snippet.strip()[:120]}"
                )

    console.print(f"\n[bold]Rule self-test[/bold]  {tested} rule(s) with cases, {passed} passed, {failed} failed")
    for line in failures:
        console.print(f"  [red]✗[/red] {line}")
    if untested:
        console.print(
            f"\n[yellow]{len(untested)} rule(s) have no test cases:[/yellow] "
            + ", ".join(untested[:10])
        )
        console.print("[dim]Add test_cases: {pass: [...], fail: [...]} to each rule.[/dim]")

    raise typer.Exit(1 if failed else 0)


# ---------------------------------------------------------------------------
# CAPTURE command — prose to verified rules
# ---------------------------------------------------------------------------

@app.command()
def capture(
    path: str = typer.Argument(".", help="Project directory"),
    from_file: Optional[str] = typer.Option(
        None, "--from", "-F",
        help="Mine a rules file for candidates (CLAUDE.md, AGENTS.md, .cursorrules, docs/*.md)",
    ),
    text: Optional[str] = typer.Option(
        None, "--text", "-t", help="Prose to convert: a post-mortem, a PR comment, one rule",
    ),
    text_file: Optional[str] = typer.Option(
        None, "--text-file", help="Read the prose from a file instead",
    ),
    author: Optional[str] = typer.Option(
        None, "--author", help="Rule author. Defaults to your git user.",
    ),
    layer: str = typer.Option("TEAM", "--layer", help="GLOBAL | TEAM | PERSONAL"),
    severity: Optional[str] = typer.Option(
        None, "--severity", help="BLOCK | WARN | NUDGE. Defaults per template.",
    ),
    incident: Optional[str] = typer.Option(None, "--incident", help="Incident id or date"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Accept every verified proposal without prompting",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show the rules that would be written, write nothing",
    ),
    llm: Optional[str] = typer.Option(
        None, "--llm", help="Use a local model for unmatched sentences: 'ollama'",
    ),
    model: str = typer.Option("qwen2.5-coder", "--model", help="Model name for --llm ollama"),
) -> None:
    """Turn CLAUDE.md, a post-mortem, or a PR comment into verified rules.

    Every proposed rule is run against generated pass/fail snippets first.
    Rules that miss their own violation, or fire on compliant code, are
    discarded with the reason shown — never written.
    """
    from . import capture as cap

    project_root = Path(path).resolve()

    # ---- gather prose -----------------------------------------------------
    sources: list[tuple[str, str]] = []
    if text:
        sources.append(("pasted text", text))
    if text_file:
        p = Path(text_file)
        if not p.is_file():
            console.print(f"[red]Not found:[/red] {p}")
            raise typer.Exit(1)
        sources.append((p.name, p.read_text()))
    if from_file:
        p = Path(from_file)
        if not p.is_file():
            # Say what was looked for and where, then offer the way forward.
            # "Not found: CLAUDE.md" leaves the user guessing whether the path
            # was wrong or the project simply has no rules file.
            console.print(f"[red]Not found:[/red] {p.resolve()}")
            siblings = [
                f.name
                for f in sorted(Path.cwd().glob("*.md"))
                if f.is_file()
            ][:8]
            extra = [
                n for n in ("AGENTS.md", ".cursorrules", ".windsurfrules",
                            ".github/copilot-instructions.md")
                if (Path.cwd() / n).is_file()
            ]
            if extra:
                console.print(
                    "\n[bold]Other rules files in this project:[/bold] "
                    + ", ".join(extra)
                )
                console.print(f"[dim]Try: astrict capture . --from {extra[0]}[/dim]")
            elif siblings:
                console.print(
                    "\n[dim]Markdown files here: " + ", ".join(siblings) + "[/dim]"
                )
                console.print(
                    "[dim]If none of those hold your rules, describe one directly:\n"
                    '  astrict capture . --text "Never call requests.get without a timeout"[/dim]'
                )
            else:
                console.print(
                    "\n[dim]This project has no rules file yet. You can state a rule "
                    "directly instead:\n"
                    '  astrict capture . --text "Never call requests.get without a timeout"[/dim]'
                )
            raise typer.Exit(1)
        sources.append((p.name, p.read_text()))

    if not sources:
        # Look for the usual suspects before falling back to interactive entry.
        found = [
            project_root / name
            for name in ("CLAUDE.md", "AGENTS.md", ".cursorrules", "CONTRIBUTING.md")
            if (project_root / name).is_file()
        ]
        if found:
            console.print("[bold]Found rules files:[/bold]")
            for i, f in enumerate(found, 1):
                console.print(f"  {i}. {f.name}")
            pick = typer.prompt("Which one? (number, or blank to type a rule yourself)", default="")
            if pick.strip().isdigit() and 1 <= int(pick) <= len(found):
                chosen = found[int(pick) - 1]
                sources.append((chosen.name, chosen.read_text()))
        if not sources:
            console.print(
                "\n[bold]Describe one rule in your own words.[/bold]\n"
                "[dim]e.g. \"Never call requests.get without a timeout — it took prod "
                "down on 2026-03-15\"[/dim]"
            )
            typed = typer.prompt("Rule")
            if not typed.strip():
                raise typer.Exit(0)
            sources.append(("your description", typed))

    # ---- extract + propose ------------------------------------------------
    all_statements: list = []
    provenance: dict = {}
    for name, body in sources:
        provenance.update(cap.extract_provenance(body))
        found = cap.extract_statements(body, source=name)
        all_statements.extend(found)
        console.print(f"[dim]{name}: {len(found)} normative statement(s)[/dim]")

    if not all_statements:
        console.print(
            "\n[yellow]No rule-like statements found.[/yellow]\n"
            "Astrict looks for normative wording — never, always, must, don't, avoid.\n"
            "Try --text with a single sentence stating the rule."
        )
        raise typer.Exit(0)

    candidates = cap.propose(all_statements)
    unmatched = [
        s for s in all_statements
        if not any(c.statement is s for c in candidates)
    ]

    if llm == "ollama" and unmatched:
        console.print(f"[dim]Asking {model} about {len(unmatched)} unmatched statement(s)…[/dim]")
        for st in unmatched[:10]:
            extra = cap.llm_propose(st, model=model)
            if extra is not None:
                candidates.append(extra)
    elif llm and llm != "ollama":
        console.print(f"[yellow]Unknown --llm backend '{llm}'. Only 'ollama' is supported.[/yellow]")

    if not candidates:
        console.print(
            f"\n[yellow]Found {len(all_statements)} statement(s) but could not map any "
            f"to a rule.[/yellow]\n"
            "Statements Astrict could not place:"
        )
        for s in all_statements[:8]:
            console.print(f"  [dim]•[/dim] {s.text[:110]}")
        console.print(
            "\n[dim]Many useful rules are not statically checkable (\"write clear commit "
            "messages\"). For the ones that are, naming the function or module in "
            "backticks helps a lot. `astrict capture --llm ollama` can also try a local "
            "model.[/dim]"
        )
        raise typer.Exit(0)

    resolved_author = author or _git_user() or "unknown"
    existing = cap.existing_rule_ids(project_root)
    kept: list[tuple[str, str]] = []   # (rule_id, yaml)
    rejected: list[tuple[str, str]] = []

    console.print(f"\n[bold]{len(candidates)} candidate rule(s)[/bold]\n")

    for cand in candidates:
        t = cand.template
        sev = (severity or t.default_severity).upper()
        rid = f"{layer.lower()}.{cand.statement.slug}"
        n = 2
        while rid in existing or any(rid == k for k, _ in kept):
            rid = f"{layer.lower()}.{cand.statement.slug}-{n}"
            n += 1

        rule_yaml = cap.render_rule(
            cand,
            layer=layer,
            severity=sev,
            author=resolved_author,
            rule_id=rid,
            incident=incident or provenance.get("incident", ""),
            decision_pr=provenance.get("decision_pr", ""),
        )

        verdict = cap.verify_rule_yaml(rule_yaml)

        console.print(f"[bold]{rid}[/bold]  [dim]({t.title})[/dim]")
        console.print(f"  from: {cand.statement.text[:120]}")
        console.print(f"  handler: {t.handler}  severity: {sev}  layer: {layer.upper()}")
        for key, value in cand.args.items():
            console.print(f"    {key} = [cyan]{value}[/cyan]")

        if not verdict.ok:
            console.print(f"  [red]✗ rejected:[/red] {verdict.reason}")
            for snippet in verdict.missed[:2]:
                console.print(f"    [dim]should have flagged:[/dim] {snippet.splitlines()[0][:80]}")
            for snippet in verdict.false_positives[:2]:
                console.print(f"    [dim]wrongly flagged:[/dim] {snippet.splitlines()[0][:80]}")
            console.print()
            rejected.append((rid, verdict.reason))
            continue

        console.print(f"  [green]✓ verified[/green] against {verdict.checked} generated case(s)")

        if not yes and not dry_run:
            if not typer.confirm("  Keep this rule?", default=True):
                console.print()
                continue
        console.print()
        kept.append((rid, rule_yaml))

    # ---- summary + write --------------------------------------------------
    if rejected:
        console.print(
            f"[yellow]{len(rejected)} candidate(s) failed verification and were not "
            f"written.[/yellow] [dim]An unverified rule that can fail a build is worse "
            f"than no rule.[/dim]"
        )

    if not kept:
        console.print("\n[yellow]Nothing to write.[/yellow]")
        raise typer.Exit(0)

    dest = cap.target_file(project_root, layer)

    if dry_run:
        console.print(f"\n[bold]Would append to {dest}:[/bold]")
        for _, rule_yaml in kept:
            console.print(rule_yaml)
        raise typer.Exit(0)

    for _, rule_yaml in kept:
        cap.append_rule(dest, rule_yaml)

    console.print(
        f"\n[bold green]Wrote {len(kept)} verified rule(s)[/bold green] to {dest}"
    )
    for rid, _ in kept:
        console.print(f"  [green]•[/green] {rid}")
    console.print(
        "\n[dim]Next: review the rationale and test_cases (the wording is yours, "
        "verbatim), then run `astrict test` and `astrict scan`.[/dim]"
    )


def _git_user() -> str:
    """Best-effort git identity, so rules get a real author by default."""
    import subprocess

    for args in (["config", "user.name"], ["config", "user.email"]):
        try:
            res = subprocess.run(
                ["git", *args], capture_output=True, text=True, timeout=5
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""
