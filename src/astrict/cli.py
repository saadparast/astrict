"""
Console entry point with a fast path for the latency-critical commands.

`astrict hook post-edit` runs on **every single file write** an agent makes. On
this machine the cost breaks down as:

    bare interpreter                 9ms
    + typer and rich                95ms     <-- pure overhead for a hook
    + astrict.hooks only           27ms
    + tree-sitter and one grammar  36ms

So routing hooks through the typer app spends roughly three times more time
building a CLI framework than analysing the code. `hook` and `mcp` take neither
options parsing worth the price nor any rich output, so they are dispatched
here by hand before typer is ever imported. Everything else goes to the full
app, where a few tens of milliseconds are invisible to a human at a terminal.
"""

from __future__ import annotations

import sys


def _fast_hook(argv: list[str]) -> int | None:
    """Dispatch `astrict hook <event>` without importing typer. Returns None if
    the arguments are anything unexpected, so the real parser can report it."""
    if len(argv) < 2 or argv[0] != "hook":
        return None
    event = argv[1]

    fail_on = "BLOCK"
    rest = argv[2:]
    i = 0
    while i < len(rest):
        if rest[i] == "--fail-on" and i + 1 < len(rest):
            fail_on = rest[i + 1]
            i += 2
        elif rest[i].startswith("--fail-on="):
            fail_on = rest[i].split("=", 1)[1]
            i += 1
        else:
            return None  # unknown flag: let typer produce a proper error

    if fail_on.upper() not in ("BLOCK", "WARN", "NUDGE"):
        return None

    from . import hooks

    if event == "pre-edit":
        return hooks.hook_pre_edit()
    if event == "post-edit":
        return hooks.hook_post_edit(fail_on)
    if event == "on-stop":
        return hooks.hook_on_stop(fail_on)
    return None


def _fast_mcp(argv: list[str]) -> int | None:
    if not argv or argv[0] != "mcp":
        return None
    root = None
    rest = argv[1:]
    if rest:
        if rest[0] == "--root" and len(rest) > 1:
            root = rest[1]
        elif rest[0].startswith("--root="):
            root = rest[0].split("=", 1)[1]
        else:
            return None
    from .mcp_server import main as mcp_main

    return mcp_main(root)


def main() -> int:
    argv = sys.argv[1:]
    for fast in (_fast_hook, _fast_mcp):
        code = fast(argv)
        if code is not None:
            return code

    from .main import app

    app()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
