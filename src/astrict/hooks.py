"""
Agent hooks — deterministic enforcement the agent cannot opt out of.

An MCP server is cooperative: the agent calls it if it feels like it. Hooks are
mandatory: the harness runs them on every edit. Both matter, and they do
different jobs.

  PreToolUse   tamper guard   — stop the agent "fixing" a violation by editing
                                .astrict/global.yaml. Without this, the most
                                efficient way for an agent to satisfy a linter
                                is to delete the rule, and agents find that.
  PostToolUse  self-correction — scan the file just written, feed violations
                                plus author and incident back in. The agent
                                fixes it before the human sees the diff.
  Stop         hard gate       — no BLOCK violations may survive the turn.

Blocking contract: exit code 2 with a message on stderr. That is the mechanism
Claude Code and Cursor both honour, for every hook event, across versions —
more portable than the newer JSON permission payloads.

Latency budget: PostToolUse runs on every single file write, so this module
imports nothing heavy at module scope. typer and rich never load here.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

PROTECTED = (
    ".astrict/global.yaml",
    ".astrict/global.yml",
    ".astrict/global.lock",
)

EXIT_OK = 0
EXIT_BLOCK = 2


def _read_event() -> dict[str, Any]:
    """Read the hook payload from stdin. Never raise — a malformed payload must
    not wedge the agent's loop."""
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _extract_paths(event: dict[str, Any]) -> list[str]:
    """Pull edited file paths out of a hook payload.

    Harnesses disagree on the shape and keep changing it, so we look in every
    plausible place rather than trusting one schema.
    """
    out: list[str] = []

    def take(value):
        if isinstance(value, str) and value:
            out.append(value)
        elif isinstance(value, list):
            for item in value:
                take(item)
        elif isinstance(value, dict):
            for key in ("file_path", "filePath", "path", "target_file"):
                if key in value:
                    take(value[key])

    for key in ("tool_input", "toolInput", "input", "params", "arguments"):
        if key in event:
            take(event[key])
    for key in ("file_path", "filePath", "path", "files", "paths", "edited_files"):
        if key in event:
            take(event[key])

    seen: set[str] = set()
    uniq = []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _root(event: dict[str, Any]) -> Path:
    from .mcp_server import find_project_root

    cwd = event.get("cwd") or event.get("workspace") or os.getcwd()
    return find_project_root(Path(cwd))


def _is_protected(root: Path, path: str) -> Optional[str]:
    try:
        rel = Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        rel = Path(path).as_posix()
    for guarded in PROTECTED:
        if rel.endswith(guarded) or rel == guarded:
            return rel
    return None


# ---------------------------------------------------------------------------
# pre-edit: tamper guard
# ---------------------------------------------------------------------------

def hook_pre_edit() -> int:
    event = _read_event()
    root = _root(event)
    for path in _extract_paths(event):
        hit = _is_protected(root, path)
        if hit:
            print(
                "BLOCKED by Astrict: "
                f"{hit} holds GLOBAL security and compliance rules and is owned by the "
                "security team, not by this session.\n"
                "You cannot resolve a violation by weakening or deleting the rule. "
                "Fix the code instead.\n"
                "If the rule genuinely cannot be satisfied, call the MCP tool "
                "astrict_request_bypass to generate an expiring, attributed exception, "
                "and tell the human you did so.",
                file=sys.stderr,
            )
            return EXIT_BLOCK
    return EXIT_OK


# ---------------------------------------------------------------------------
# post-edit: instant self-correction
# ---------------------------------------------------------------------------

def hook_post_edit(fail_on: str = "BLOCK") -> int:
    event = _read_event()
    root = _root(event)
    paths = [p for p in _extract_paths(event) if p]
    if not paths:
        return EXIT_OK

    from .engine import Engine
    from .loader import RuleLoader
    from .mcp_server import render_for_agent, Workspace

    ws = Workspace(root)
    rules = ws.rules
    if not rules:
        return EXIT_OK

    targets = [ws.resolve(p) for p in paths]
    targets = [t for t in targets if t.is_file()]
    if not targets:
        return EXIT_OK

    engine = Engine()
    result = engine.scan_paths(targets, rules, project_root=root)

    if engine.errors:
        # A broken analysis environment must be visible, not silently clean.
        print(
            "Astrict could not analyse the file(s):\n"
            + "\n".join(f"  - {e}" for e in engine.errors),
            file=sys.stderr,
        )

    if not result.violations:
        return EXIT_OK

    threshold = {"BLOCK": 3, "WARN": 2, "NUDGE": 1}.get(fail_on.upper(), 3)
    worst = max(v.effective_severity.value for v in result.violations)

    text = render_for_agent(result, ws, "Astrict found violations in what you just wrote.")
    print(text, file=sys.stderr)

    if worst >= threshold:
        print(
            "\nFix these now, in this turn, before doing anything else.",
            file=sys.stderr,
        )
        return EXIT_BLOCK
    return EXIT_OK


# ---------------------------------------------------------------------------
# on-stop: hard gate
# ---------------------------------------------------------------------------

def hook_on_stop(fail_on: str = "BLOCK") -> int:
    event = _read_event()
    root = _root(event)

    # Guard against an infinite stop loop: if we have already blocked this
    # session twice, let the turn end and leave it to CI. A hook that can never
    # be satisfied is worse than one that gives up and reports.
    if event.get("stop_hook_active") or event.get("stopHookActive"):
        return EXIT_OK

    from .engine import Engine
    from .mcp_server import changed_files, render_for_agent, Workspace

    ws = Workspace(root)
    rules = ws.rules
    if not rules:
        return EXIT_OK

    files = changed_files(root)
    if not files:
        return EXIT_OK

    engine = Engine()
    result = engine.scan_paths(files, rules, project_root=root)
    threshold = {"BLOCK": 3, "WARN": 2, "NUDGE": 1}.get(fail_on.upper(), 3)
    offending = [v for v in result.violations if v.effective_severity.value >= threshold]
    if not offending:
        return EXIT_OK

    from .model import ScanResult

    text = render_for_agent(
        ScanResult(violations=offending, files_scanned=result.files_scanned,
                   rules_applied=result.rules_applied),
        ws,
        "You cannot finish yet — Astrict violations remain in your changes.",
    )
    print(text, file=sys.stderr)
    return EXIT_BLOCK


# ---------------------------------------------------------------------------
# Installer
# ---------------------------------------------------------------------------

def _merge_claude_hooks(existing: dict, astrict_hooks: dict) -> dict:
    """Merge our hooks into an existing settings.json without clobbering.

    People already have hooks configured. Overwriting their file is the fastest
    way to get uninstalled.
    """
    out = dict(existing)
    hooks = dict(out.get("hooks") or {})
    for event, entries in astrict_hooks.items():
        current = list(hooks.get(event) or [])
        # Drop any previous astrict entries so re-running install is idempotent.
        cleaned = []
        for entry in current:
            cmds = [h.get("command", "") for h in (entry.get("hooks") or [])]
            if any("astrict hook" in c for c in cmds):
                continue
            cleaned.append(entry)
        hooks[event] = cleaned + entries
    out["hooks"] = hooks
    return out


def claude_hook_config() -> dict:
    return {
        "PreToolUse": [
            {
                "matcher": "Edit|Write|MultiEdit|NotebookEdit",
                "hooks": [{"type": "command", "command": "astrict hook pre-edit"}],
            }
        ],
        "PostToolUse": [
            {
                "matcher": "Edit|Write|MultiEdit",
                "hooks": [{"type": "command", "command": "astrict hook post-edit"}],
            }
        ],
        "Stop": [
            {
                "hooks": [
                    {"type": "command", "command": "astrict hook on-stop --fail-on BLOCK"}
                ]
            }
        ],
    }


def mcp_config() -> dict:
    return {
        "mcpServers": {
            "astrict": {
                "command": "astrict",
                "args": ["mcp"],
                "env": {},
            }
        }
    }


def cursor_hook_config() -> dict:
    return {
        "version": 1,
        "hooks": {
            "afterFileEdit": [{"command": "astrict hook post-edit"}],
            "beforeSubmitPrompt": [],
            "stop": [{"command": "astrict hook on-stop --fail-on BLOCK"}],
        },
    }


def _write_json_merged(path: Path, payload: dict, merge) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict = {}
    if path.exists():
        try:
            existing = json.loads(path.read_text() or "{}")
        except json.JSONDecodeError:
            backup = path.with_suffix(path.suffix + ".astrict-backup")
            backup.write_text(path.read_text())
            return f"{path} was not valid JSON; left it alone and saved a copy to {backup.name}"
    merged = merge(existing, payload)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return f"wrote {path}"


def install(
    root: Path,
    claude: bool = True,
    cursor: bool = False,
    mcp: bool = True,
) -> list[str]:
    """Wire Astrict into the agent harnesses. Idempotent."""
    notes: list[str] = []

    if claude:
        notes.append(
            _write_json_merged(
                root / ".claude" / "settings.json",
                claude_hook_config(),
                lambda existing, payload: _merge_claude_hooks(existing, payload),
            )
        )

    if mcp:
        def merge_mcp(existing: dict, payload: dict) -> dict:
            out = dict(existing)
            servers = dict(out.get("mcpServers") or {})
            servers.update(payload["mcpServers"])
            out["mcpServers"] = servers
            return out

        notes.append(_write_json_merged(root / ".mcp.json", mcp_config(), merge_mcp))

    if cursor:
        def merge_cursor(existing: dict, payload: dict) -> dict:
            out = dict(existing) or {}
            out.setdefault("version", payload["version"])
            hooks = dict(out.get("hooks") or {})
            for event, entries in payload["hooks"].items():
                current = [
                    h
                    for h in (hooks.get(event) or [])
                    if "astrict hook" not in str(h.get("command", ""))
                ]
                hooks[event] = current + entries
            out["hooks"] = hooks
            return out

        notes.append(
            _write_json_merged(root / ".cursor" / "hooks.json", cursor_hook_config(), merge_cursor)
        )

    # CODEOWNERS: make the tamper guard real at review time too, not just locally.
    co = root / ".github" / "CODEOWNERS"
    line = ".astrict/global.yaml @security-team\n"
    try:
        if co.exists():
            if ".astrict/global.yaml" not in co.read_text():
                with co.open("a") as fh:
                    fh.write(line)
                notes.append(f"appended .astrict/global.yaml owner to {co}")
        else:
            co.parent.mkdir(parents=True, exist_ok=True)
            co.write_text(
                "# Astrict GLOBAL rules are security-owned.\n"
                "# Replace @security-team with the right handle for your org.\n" + line
            )
            notes.append(f"created {co}")
    except OSError as exc:
        notes.append(f"could not update CODEOWNERS: {exc}")

    return notes
