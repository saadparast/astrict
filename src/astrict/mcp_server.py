"""
Astrict MCP server — stdio transport, zero network, zero extra dependencies.

Why hand-rolled instead of the MCP SDK: this process is spawned by every agent
session, and the same formatting layer is reused by the file-write hooks, which
have a sub-100ms budget. The stdio transport is newline-delimited JSON-RPC 2.0
and the surface we need is four methods. Pulling in an SDK (plus anyio and its
transitive stack) to get those four methods would cost more startup time than
the actual analysis.

Design principle for every tool below: **an agent is not a human reading a
report.** It has a token budget and it acts on imperatives. So each response
leads with what to do, carries the rationale that makes the fix stick
(the author, the incident, the article), and omits everything decorative.

The highest-leverage tool here is ``astrict_list_constraints``. Correcting an
agent after it writes bad code costs a full edit cycle; telling it the rules
for ``src/payments/`` *before* it starts costs about 200 tokens. Prevention is
an order of magnitude cheaper than correction.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .__version__ import __version__

# Spec revisions this server understands. We echo the client's choice when we
# know it, otherwise we answer with our newest and let the client decide.
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
PREFERRED_PROTOCOL = SUPPORTED_PROTOCOLS[0]


# Hooks reuse this module's formatting, and hook stderr is fed verbatim into
# the agent's context. Diagnostics are therefore off unless we are actually
# running as the MCP server, where stderr is just a log file.
_LOG_ENABLED = False


def set_logging(enabled: bool) -> None:
    global _LOG_ENABLED
    _LOG_ENABLED = enabled


def log(msg: str) -> None:
    """Diagnostics go to stderr. stdout is the JSON-RPC channel and must stay
    clean — a stray print corrupts the stream and the agent silently loses the
    server."""
    if _LOG_ENABLED or os.environ.get("ASTRICT_DEBUG"):
        print(f"[astrict-mcp] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Project state, with cheap hot reload
# ---------------------------------------------------------------------------

def find_project_root(start: Optional[Path] = None) -> Path:
    """Walk up looking for .astrict/, falling back to a git root, then cwd."""
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / ".astrict").is_dir():
            return candidate
    for candidate in [cur, *cur.parents]:
        if (candidate / ".git").exists():
            return candidate
    return cur


class Workspace:
    """Holds rules and the engine, reloading rules when the YAML changes.

    Rule files get edited mid-session — often by the agent itself, at the
    user's request. A server that caches rules for its whole lifetime would
    quietly enforce a stale policy.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._rules: list = []
        self._stamp: tuple = ()
        self._engine = None

    def _rule_stamp(self) -> tuple:
        d = self.root / ".astrict"
        if not d.is_dir():
            return ()
        return tuple(
            sorted((p.name, p.stat().st_mtime_ns) for p in d.glob("*.y*ml"))
        )

    @property
    def engine(self):
        from .engine import Engine

        if self._engine is None:
            self._engine = Engine()
        # Reset per-call diagnostics so one bad file does not leak forever.
        self._engine.errors = []
        self._engine.suppressed = []
        self._engine.bad_suppressions = []
        return self._engine

    @property
    def rules(self) -> list:
        stamp = self._rule_stamp()
        if stamp != self._stamp or not self._rules:
            from .loader import RuleLoader

            self._rules = RuleLoader().load_project(self.root)
            self._stamp = stamp
            log(f"loaded {len(self._rules)} rules from {self.root / '.astrict'}")
        return self._rules

    def resolve(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else (self.root / p)

    def rel(self, path: Path) -> str:
        try:
            return str(Path(path).resolve().relative_to(self.root))
        except (ValueError, OSError):
            return str(path)


# ---------------------------------------------------------------------------
# Agent-facing rendering
# ---------------------------------------------------------------------------

def violation_dict(v, workspace: Workspace) -> dict[str, Any]:
    p = v.rule.provenance
    out: dict[str, Any] = {
        "rule": v.rule.id,
        "severity": v.effective_severity.name,
        "layer": v.rule.layer.name,
        "file": v.file_path,
        "line": v.line,
        "column": v.column,
        "problem": (v.rule.message or v.rule.description or "").strip(),
        "why_it_fired": v.note,
        "code": v.matched_text,
        "author": p.author,
    }
    if v.rule.fix:
        out["fix"] = v.rule.fix.strip()
    if p.rationale:
        out["rationale"] = p.rationale.strip()
    if p.incident:
        out["incident"] = p.incident
    if p.decision_pr:
        out["decision_pr"] = p.decision_pr
    if p.tags:
        out["tags"] = list(p.tags)
    if v.severity_capped:
        out["note"] = v.cap_reason
    if v.effective_severity.name == "BLOCK":
        out["action_required"] = (
            "You must fix this before finishing. This is a GLOBAL/BLOCK rule and "
            "cannot be waived by editing or deleting the rule file. If a bypass is "
            "genuinely required, call astrict_request_bypass to generate an "
            "expiring, attributed exception."
        )
    return out


def render_for_agent(result, workspace: Workspace, header: str) -> str:
    """Compact, imperative text. Agents act on instructions, not on reports."""
    vs = result.violations
    if not vs:
        return f"{header}\nāœ“ No Astrict violations. {result.files_scanned} file(s), {result.rules_applied} rule(s) applied."

    order = {"BLOCK": 0, "WARN": 1, "NUDGE": 2}
    vs = sorted(vs, key=lambda v: (order.get(v.effective_severity.name, 9), v.file_path, v.line))

    blocking = [v for v in vs if v.effective_severity.name == "BLOCK"]
    lines = [header]
    if blocking:
        lines.append(
            f"āœ— {len(blocking)} BLOCKING violation(s) — fix these before you finish your turn."
        )
    else:
        lines.append(f"{len(vs)} advisory violation(s).")
    lines.append("")

    for v in vs:
        p = v.rule.provenance
        lines.append(f"[{v.effective_severity.name}] {v.rule.id}  {v.file_path}:{v.line}")
        msg = (v.rule.message or v.rule.description or "").strip().splitlines()
        if msg:
            lines.append(f"  problem: {msg[0].strip()}")
        if v.note:
            lines.append(f"  detected: {v.note}")
        if v.matched_text:
            lines.append(f"  code: {v.matched_text.splitlines()[0][:120]}")
        if v.rule.fix:
            fix = v.rule.fix.strip().replace("\n", "\n          ")
            lines.append(f"  fix: {fix}")
        attribution = f"  rule by {p.author}"
        if p.incident:
            attribution += f" after incident {p.incident}"
        lines.append(attribution)
        if p.rationale:
            lines.append(f"  why: {p.rationale.strip().splitlines()[0][:200]}")
        lines.append("")

    if blocking:
        lines.append(
            "Do not delete or weaken the rule to make this pass. Change the code."
        )
    return "\n".join(lines)


def changed_files(root: Path, base: str = "HEAD") -> list[Path]:
    """Files changed vs `base`, plus untracked — agents write new files."""
    import subprocess

    out: list[Path] = []
    cmds = [
        ["git", "diff", "--name-only", "--diff-filter=ACMR", base],
        ["git", "diff", "--name-only", "--diff-filter=ACMR", "--cached", base],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    for cmd in cmds:
        try:
            res = subprocess.run(
                cmd, cwd=root, capture_output=True, text=True, timeout=10
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if res.returncode != 0:
            continue
        for line in res.stdout.splitlines():
            line = line.strip()
            if line:
                out.append(root / line)
    # de-dupe, keep order
    seen: set[str] = set()
    uniq = []
    for p in out:
        key = str(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_scan_file(ws: Workspace, args: dict) -> dict:
    path = args.get("path") or args.get("file_path")
    if not path:
        raise ValueError("`path` is required")
    target = ws.resolve(path)
    if not target.is_file():
        return {"text": f"File not found: {target}", "data": {"violations": []}}

    engine = ws.engine
    result = engine.scan_paths([target], ws.rules, project_root=ws.root)
    data = {
        "summary": result.summary(),
        "violations": [violation_dict(v, ws) for v in result.violations],
        "suppressed": [
            {"rule": v.rule.id, "line": v.line, "bypass": v.suppressed_by}
            for v in engine.suppressed
        ],
        "errors": engine.errors,
    }
    text = render_for_agent(result, ws, f"Astrict scan: {ws.rel(target)}")
    if engine.errors:
        text += "\n\nāš  Astrict could not analyse everything:\n" + "\n".join(
            f"  - {e}" for e in engine.errors
        )
    return {"text": text, "data": data}


def tool_scan_diff(ws: Workspace, args: dict) -> dict:
    base = args.get("base", "HEAD")
    files = changed_files(ws.root, base)
    if not files:
        return {
            "text": f"No changed files vs {base}. Nothing to scan.",
            "data": {"violations": []},
        }
    engine = ws.engine
    result = engine.scan_paths(files, ws.rules, project_root=ws.root)
    data = {
        "summary": result.summary(),
        "violations": [violation_dict(v, ws) for v in result.violations],
        "errors": engine.errors,
    }
    header = f"Astrict scan of {result.files_scanned} changed file(s) vs {base}"
    return {"text": render_for_agent(result, ws, header), "data": data}


def tool_check_snippet(ws: Workspace, args: dict) -> dict:
    code = args.get("code")
    if not code:
        raise ValueError("`code` is required")
    language = args.get("language", "python")
    intended = args.get("intended_path", "<snippet>")

    engine = ws.engine
    result = engine.scan_snippet(code, ws.rules, language=language, virtual_path=intended)
    data = {
        "summary": result.summary(),
        "violations": [violation_dict(v, ws) for v in result.violations],
        "errors": engine.errors,
    }
    header = f"Astrict pre-write check ({language}, as {intended})"
    text = render_for_agent(result, ws, header)
    if not result.violations:
        text += "\nSafe to write."
    return {"text": text, "data": data}


def tool_explain_rule(ws: Workspace, args: dict) -> dict:
    rule_id = args.get("rule_id")
    if not rule_id:
        raise ValueError("`rule_id` is required")
    rule = next((r for r in ws.rules if r.id == rule_id), None)
    if rule is None:
        known = ", ".join(sorted(r.id for r in ws.rules)) or "(none loaded)"
        return {
            "text": f"No rule `{rule_id}`. Loaded rules: {known}",
            "data": {"found": False},
        }
    p = rule.provenance
    data = {
        "found": True,
        "id": rule.id,
        "layer": rule.layer.name,
        "severity": rule.severity.name,
        "author": p.author,
        "created": p.created,
        "rationale": p.rationale,
        "incident": p.incident,
        "decision_pr": p.decision_pr,
        "references": list(p.references),
        "tags": list(p.tags),
        "message": rule.message,
        "fix": rule.fix,
        "pattern": {"type": rule.pattern.type.value, "handler": rule.pattern.handler},
    }
    lines = [
        f"{rule.id}  [{rule.layer.name} / {rule.severity.name}]",
        f"author: {p.author}" + (f"   created: {p.created}" if p.created else ""),
    ]
    if p.incident:
        lines.append(f"incident: {p.incident}")
    if p.decision_pr:
        lines.append(f"decision: {p.decision_pr}")
    if p.rationale:
        lines.append(f"\nwhy this rule exists:\n{p.rationale.strip()}")
    if rule.message:
        lines.append(f"\nmessage:\n{rule.message.strip()}")
    if rule.fix:
        lines.append(f"\ncorrect form:\n{rule.fix.strip()}")
    if p.references:
        lines.append("\nreferences:\n" + "\n".join(f"  - {r}" for r in p.references))
    return {"text": "\n".join(lines), "data": data}


def tool_list_constraints(ws: Workspace, args: dict) -> dict:
    """Pre-flight briefing for a directory.

    Call this *before* writing code in an unfamiliar area. It is far cheaper
    than being corrected afterwards.
    """
    import fnmatch

    directory = args.get("directory", ".")
    language = args.get("language")
    probe = str(Path(directory) / "probe.py")

    applicable = []
    for rule in ws.rules:
        if not rule.enabled:
            continue
        if language and rule.scope.languages and language not in rule.scope.languages:
            continue
        if rule.scope.include and rule.scope.include != ["**/*"]:
            pats = rule.scope.include
            if not any(
                fnmatch.fnmatch(probe, pat) or fnmatch.fnmatch(str(directory).rstrip("/") + "/x", pat)
                for pat in pats
            ):
                # Keep it if the directory itself is plausibly covered.
                if not any(str(directory).strip("./") in pat for pat in pats):
                    continue
        applicable.append(rule)

    order = {"GLOBAL": 0, "TEAM": 1, "PERSONAL": 2}
    applicable.sort(key=lambda r: (order.get(r.layer.name, 9), -r.severity.value, r.id))

    data = {
        "directory": str(directory),
        "count": len(applicable),
        "constraints": [
            {
                "id": r.id,
                "layer": r.layer.name,
                "severity": r.severity.name,
                "requirement": (r.description or r.message or "").strip().splitlines()[0]
                if (r.description or r.message)
                else r.id,
                "fix": r.fix.strip() if r.fix else "",
                "author": r.provenance.author,
                "incident": r.provenance.incident,
            }
            for r in applicable
        ],
    }

    if not applicable:
        return {
            "text": f"No Astrict constraints configured for {directory}.",
            "data": data,
        }

    lines = [
        f"Astrict constraints in effect for {directory} ({len(applicable)} rules).",
        "Write code that satisfies these from the start.",
        "",
    ]
    for r in applicable:
        req = (r.description or r.message or r.id).strip().splitlines()[0]
        lines.append(f"- [{r.layer.name}/{r.severity.name}] {r.id}: {req}")
        if r.fix:
            lines.append(f"    use: {r.fix.strip().splitlines()[0]}")
        if r.provenance.incident:
            lines.append(f"    caused by incident {r.provenance.incident}")
    lines.append("")
    lines.append(
        "BLOCK rules cannot be waived by editing .astrict/. Satisfy them in the code."
    )
    return {"text": "\n".join(lines), "data": data}


def tool_request_bypass(ws: Workspace, args: dict) -> dict:
    """Generate a well-formed expiring bypass comment.

    This exists so that an agent facing a genuinely blocking rule has a
    legitimate, auditable path. Without it, the agent's next idea is to delete
    the rule from .astrict/ — which the PreToolUse tamper guard blocks, leaving
    it stuck in a loop.
    """
    from datetime import date, timedelta

    rule_id = args.get("rule_id")
    reason = args.get("reason")
    if not rule_id or not reason:
        raise ValueError("`rule_id` and `reason` are both required")

    rule = next((r for r in ws.rules if r.id == rule_id), None)
    days = int(args.get("days", 14))
    days = max(1, min(days, 90))
    expires = (date.today() + timedelta(days=days)).isoformat()
    owner = args.get("owner", "")

    comment_prefix = "//" if args.get("language") in ("javascript", "typescript", "go", "java") else "#"
    needs_owner = rule is not None and rule.layer.name == "GLOBAL"
    if needs_owner and not owner:
        return {
            "text": (
                f"`{rule_id}` is a GLOBAL rule, so a bypass requires an explicit owner.\n"
                "Ask the human which handle should own this exception, then call again "
                "with owner=\"@handle\". Do not invent one."
            ),
            "data": {"ok": False, "needs": "owner"},
        }

    parts = [f"{comment_prefix} astrict-ignore {rule_id}", f"expires={expires}"]
    if owner:
        parts.append(f"owner={owner}")
    parts.append(f'reason="{reason}"')
    comment = " ".join(parts)

    return {
        "text": (
            "Add this comment on the line above the offending code:\n\n"
            f"  {comment}\n\n"
            f"It stops suppressing on {expires}, after which CI fails again. "
            "Tell the human you added a time-boxed bypass and why — do not add one silently."
        ),
        "data": {"ok": True, "comment": comment, "expires": expires, "rule_id": rule_id},
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "astrict_list_constraints",
        "description": (
            "List the team's enforced coding constraints for a directory BEFORE writing "
            "code there. Returns each rule, its severity, the required form, and the "
            "incident that caused it. Call this first when you start work in an "
            "unfamiliar part of the repo — satisfying the rules up front is much cheaper "
            "than being blocked afterwards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "directory": {
                    "type": "string",
                    "description": "Repo-relative directory, e.g. 'src/payments/'. Defaults to '.'",
                },
                "language": {
                    "type": "string",
                    "description": "Optional language filter, e.g. 'python'",
                },
            },
        },
    },
    {
        "name": "astrict_check_snippet",
        "description": (
            "Validate code in memory BEFORE writing it to disk. Returns any violations "
            "with the required fix. Use this whenever you are about to write or edit a "
            "file in an area with GLOBAL/BLOCK rules — it avoids a wasted write-then-fix "
            "cycle."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "The code you intend to write"},
                "language": {
                    "type": "string",
                    "description": "python | javascript | typescript | go | java | rust | c | cpp",
                    "default": "python",
                },
                "intended_path": {
                    "type": "string",
                    "description": "Where it will be written, so path-scoped rules apply",
                },
            },
            "required": ["code"],
        },
    },
    {
        "name": "astrict_scan_file",
        "description": (
            "Scan one file on disk and return violations with author attribution, the "
            "originating incident, and the exact fix. Use after editing a file."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path, absolute or repo-relative"}
            },
            "required": ["path"],
        },
    },
    {
        "name": "astrict_scan_diff",
        "description": (
            "Scan only the files changed versus a git ref (default HEAD), including "
            "untracked files. Use before committing or opening a PR to confirm your "
            "whole change set is clean."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base": {"type": "string", "description": "Git ref to diff against", "default": "HEAD"}
            },
        },
    },
    {
        "name": "astrict_explain_rule",
        "description": (
            "Get the full story behind a rule id: who wrote it, when, the rationale, the "
            "incident or decision PR it came from, and the correct code form. Use this "
            "when you need to explain a violation to the human, or to understand why a "
            "rule exists before proposing a change."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rule_id": {"type": "string", "description": "e.g. 'global.no-float-money'"}
            },
            "required": ["rule_id"],
        },
    },
    {
        "name": "astrict_request_bypass",
        "description": (
            "Generate a correctly-formed, expiring, attributed bypass comment for a rule "
            "you genuinely cannot satisfy. This is the ONLY legitimate way to waive a "
            "rule — never edit or delete files in .astrict/ to make a violation go away. "
            "Always tell the human you are adding a bypass."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rule_id": {"type": "string"},
                "reason": {"type": "string", "description": "Why the rule cannot be satisfied now"},
                "days": {"type": "integer", "description": "Days until it expires (1-90)", "default": 14},
                "owner": {"type": "string", "description": "@handle accountable for it (required for GLOBAL rules)"},
                "language": {"type": "string", "description": "Used to pick the comment syntax"},
            },
            "required": ["rule_id", "reason"],
        },
    },
]

HANDLERS: dict[str, Callable[[Workspace, dict], dict]] = {
    "astrict_list_constraints": tool_list_constraints,
    "astrict_check_snippet": tool_check_snippet,
    "astrict_scan_file": tool_scan_file,
    "astrict_scan_diff": tool_scan_diff,
    "astrict_explain_rule": tool_explain_rule,
    "astrict_request_bypass": tool_request_bypass,
}


# ---------------------------------------------------------------------------
# JSON-RPC plumbing
# ---------------------------------------------------------------------------

class Server:
    def __init__(self, root: Optional[Path] = None) -> None:
        self.ws = Workspace(root or find_project_root())
        self.initialized = False

    # -- framing ---------------------------------------------------------
    def _send(self, payload: dict) -> None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def _result(self, req_id, result) -> None:
        self._send({"jsonrpc": "2.0", "id": req_id, "result": result})

    def _error(self, req_id, code: int, message: str, data=None) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._send({"jsonrpc": "2.0", "id": req_id, "error": err})

    # -- dispatch --------------------------------------------------------
    def handle(self, msg: dict) -> None:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        is_notification = "id" not in msg

        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOLS else PREFERRED_PROTOCOL
            self.initialized = True
            self._result(
                req_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "astrict", "version": __version__},
                    "instructions": (
                        "Astrict enforces this team's own coding rules, with the author "
                        "and the incident behind each one. Call astrict_list_constraints "
                        "before writing code in a new area, astrict_check_snippet before "
                        "writing a file, and astrict_scan_diff before you finish. Never "
                        "edit .astrict/ to silence a violation; use "
                        "astrict_request_bypass if a rule truly cannot be met."
                    ),
                },
            )
            return

        if method in ("notifications/initialized", "initialized"):
            return  # notification, no reply

        if method == "ping":
            self._result(req_id, {})
            return

        if method == "tools/list":
            self._result(req_id, {"tools": TOOLS})
            return

        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            handler = HANDLERS.get(name)
            if handler is None:
                self._error(req_id, -32602, f"Unknown tool: {name}")
                return
            started = time.time()
            try:
                out = handler(self.ws, args)
            except ValueError as exc:
                self._result(
                    req_id,
                    {"content": [{"type": "text", "text": f"Invalid arguments: {exc}"}], "isError": True},
                )
                return
            except Exception as exc:  # never kill the session over one call
                log(f"tool {name} failed: {exc!r}")
                self._result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"astrict {name} failed: {exc}"}],
                        "isError": True,
                    },
                )
                return
            elapsed = (time.time() - started) * 1000
            log(f"{name} in {elapsed:.0f}ms")
            content = [{"type": "text", "text": out.get("text", "")}]
            payload: dict[str, Any] = {"content": content, "isError": False}
            if "data" in out:
                payload["structuredContent"] = out["data"]
            self._result(req_id, payload)
            return

        if is_notification:
            return
        self._error(req_id, -32601, f"Method not found: {method}")

    # -- loop ------------------------------------------------------------
    def serve_forever(self, stdin=None, stdout=None) -> int:
        stdin = stdin or sys.stdin
        log(f"serving from project root {self.ws.root}")
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                log(f"bad JSON: {exc}")
                self._error(None, -32700, "Parse error")
                continue
            if isinstance(msg, list):
                for item in msg:
                    self.handle(item)
                continue
            if not isinstance(msg, dict):
                self._error(None, -32600, "Invalid Request")
                continue
            try:
                self.handle(msg)
            except Exception as exc:  # pragma: no cover
                log(f"handler crashed: {exc!r}")
                if "id" in msg:
                    self._error(msg.get("id"), -32603, f"Internal error: {exc}")
        log("stdin closed, exiting")
        return 0


def main(root: Optional[str] = None) -> int:
    set_logging(True)
    base = Path(root) if root else None
    if os.environ.get("ASTRICT_PROJECT_ROOT"):
        base = Path(os.environ["ASTRICT_PROJECT_ROOT"])
    return Server(base).serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
