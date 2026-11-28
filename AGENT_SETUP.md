# Astrict for AI coding agents

Two layers, doing different jobs. You want both.

| Layer | Nature | What it gets you |
|---|---|---|
| **MCP server** (`astrict mcp`) | Cooperative — the agent calls it when useful | Pre-flight constraint briefings, pre-write validation, rule provenance on demand |
| **Hooks** (`astrict hook …`) | Mandatory — the harness runs them | The agent cannot skip enforcement, cannot edit the rules, cannot end its turn dirty |

An MCP server alone is a suggestion: a long-running agent will stop calling it.
Hooks alone are a stick with no carrot: the agent gets blocked without ever
being told the rules up front. Together they close the loop.

## Install

```bash
pip install astrict
cd your-project
astrict init                  # creates .astrict/{global,team,personal}.yaml
astrict agent install --all   # wires Claude Code + Cursor + MCP
```

Then restart your agent session. Verify with:

```bash
astrict agent status
```

## What `agent install` writes

It merges into existing files and is idempotent — your own hooks and settings survive.

**`.mcp.json`** — registers the server at project scope:

```json
{ "mcpServers": { "astrict": { "command": "astrict", "args": ["mcp"] } } }
```

**`.claude/settings.json`** — three lifecycle hooks:

```json
{
  "hooks": {
    "PreToolUse":  [{ "matcher": "Edit|Write|MultiEdit|NotebookEdit",
                      "hooks": [{ "type": "command", "command": "astrict hook pre-edit" }] }],
    "PostToolUse": [{ "matcher": "Edit|Write|MultiEdit",
                      "hooks": [{ "type": "command", "command": "astrict hook post-edit" }] }],
    "Stop":        [{ "hooks": [{ "type": "command", "command": "astrict hook on-stop --fail-on BLOCK" }] }]
  }
}
```

**`.github/CODEOWNERS`** — assigns `.astrict/global.yaml` to the security team, so
the tamper guard holds at review time too, not only on the developer's machine.

## The three hooks

**`pre-edit` — tamper guard.** Refuses any edit to `.astrict/global.yaml` or
`.astrict/global.lock`. This matters more than it sounds: when an agent is
blocked by a linter, deleting the rule is the shortest path to a green build,
and agents find it. Exit code 2, with an explanation routed back into context
telling it to use `astrict_request_bypass` instead.

**`post-edit` — instant self-correction.** Scans the file just written and
feeds back the violation, the rule's author, the incident that caused it, and
the exact fix. The agent corrects itself before you see the diff.

**`on-stop` — hard gate.** Scans the whole changeset and refuses to let the turn
end while BLOCK violations remain. Honours `stop_hook_active` so it cannot spin
forever on something unsatisfiable; after that it lets the turn end and leaves
it to CI.

All three block via **exit code 2 with a message on stderr** — the mechanism
Claude Code and Cursor both honour, on every hook event, across versions.

## MCP tools

Ordered by how much leverage they give you.

### `astrict_list_constraints` — call this first
Pre-flight briefing for a directory: every rule in force, its severity, the
required form, and the incident behind it. Correcting an agent after a bad write
costs a full edit cycle; telling it the rules for `src/payments/` beforehand
costs about 200 tokens.

### `astrict_check_snippet` — validate before writing
Scans code in memory against the real rule set. The cheapest possible place to
catch a violation is before it reaches disk.

### `astrict_scan_file` / `astrict_scan_diff`
After an edit, and before committing. `scan_diff` covers changed **and**
untracked files, because agents create new files constantly.

### `astrict_explain_rule`
The full story: author, date, rationale, incident, decision PR, correct form.
This is what the agent uses to explain a violation to you in your own team's
terms rather than generic lint-speak.

### `astrict_request_bypass`
Generates a correctly-formed expiring bypass:

```python
# astrict-ignore global.no-float-money expires=2026-12-12 owner=@lead reason="INC-412"
```

`expires` and `reason` are mandatory; GLOBAL rules also require `owner`, and the
tool refuses to invent one — it tells the agent to ask you. When the date
passes, the comment stops suppressing and CI fails again on its own. No cleanup
ticket, no drift.

This tool exists so a blocked agent has a legitimate path. Without one, its next
idea is to edit `.astrict/`, which the tamper guard blocks, and it gets stuck.

## Other MCP clients

Anything that speaks MCP over stdio works — Windsurf, Cline, Codex CLI, Zed:

```json
{ "mcpServers": { "astrict": { "command": "astrict", "args": ["mcp"] } } }
```

The server is local-only: no network calls, no telemetry, source never leaves
the machine. It hot-reloads `.astrict/*.yaml` when the files change, so editing
a rule mid-session takes effect immediately.

## Writing rules agents respect

Use `type: ast` with a handler, not regex. Available handlers:

| Handler | Catches |
|---|---|
| `call_missing_kwarg` | `requests.get(url)` with no `timeout=` |
| `assignment_type` | float assigned to a money-named variable, including indirectly |
| `arg_matches_identifier` | PII identifiers passed into loggers |
| `hardcoded_literal` | secrets assigned as string literals |
| `sql_injection` | SQL built by concatenation or interpolation |
| `import_forbidden` | banned modules |
| `call_forbidden` | banned calls |
| `query` | raw tree-sitter S-expression escape hatch |

Always declare `test_cases`, and put your false-positive traps in `pass`:

```yaml
      test_cases:
        fail:
          - |
            import requests
            requests.get(url)
        pass:
          - |
            import requests
            requests.get(url, timeout=10)
```

`astrict test` runs them. A BLOCK rule without test cases fails `astrict validate`,
on purpose: an unproven rule that can fail a build is a liability, and one bad
regex is all it takes for a team to switch the tool off for good.
