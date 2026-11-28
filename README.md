<h1 align="center">🛡️ Astrict</h1>

<p align="center"><strong>CLAUDE.md is context. Astrict is enforcement.</strong></p>

<p align="center">
  <a href="https://pypi.org/project/astrict/"><img alt="PyPI" src="https://img.shields.io/pypi/v/astrict"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <img alt="Python" src="https://img.shields.io/pypi/pyversions/astrict">
  <img alt="Local only" src="https://img.shields.io/badge/cloud-none-success">
</p>

Your team's architecture decisions, outage lessons and business rules live in
`CLAUDE.md`, `.cursorrules` and `AGENTS.md`. Anthropic's own documentation calls
those files **"context, not enforced configuration."** Cursor calls its rules
files "included at the start of the model context." They are advice, and halfway
through a long session the agent takes the shortest path to a working diff
instead.

Astrict turns those same rules into AST checks that run on every file the agent
writes, with the author and the incident attached. The agent cannot skip them,
cannot delete them, and cannot end its turn while a blocking one is open.

> [!WARNING]
> **Install from source, not PyPI, for now.** The `astrict 2.0.0` release on PyPI
> is broken — its distribution shipped without the package code, so the CLI fails
> on import. It will be yanked and replaced by 2.1.0 shortly. Until then:
>
> ```bash
> pip install git+https://github.com/saadparast/astrict@v2.1.0
> ```

```bash
pip install git+https://github.com/saadparast/astrict@v2.1.0
astrict init
astrict agent install --all
```

Sixty seconds. No account, no cloud, no telemetry. Your source never leaves the machine.

<!-- TODO: 30-second GIF goes here.
     Claude Code edits a payment file → float money → hook blocks with
     "🔥 caused the 2026-03-15 outage" → agent rewrites with Decimal, unprompted. -->

---

## The thing it does that nothing else does

```python
# Your agent writes this. It looks completely fine.
def refund(order):
    amount = order.subtotal * 1.08
    return gateway.post(REFUND_URL, json={"amount": amount})
```

```
[BLOCK] global.no-float-money  src/payments/refund.py:2
  problem: Float used for a monetary value.
  detected: arithmetic on float literal
  fix: from decimal import Decimal
  rule by security@yourcompany.com
  why: Binary floating point cannot represent most decimal fractions, so money
       arithmetic drifts. Over a ledger this produces reconciliation breaks.

[WARN] team.no-requests-without-timeout  src/payments/refund.py:3
  problem: HTTP request without an explicit timeout.
  detected: missing `timeout=`
  fix: gateway.post(REFUND_URL, json=..., timeout=10)
  rule by @senior-backend-dev after incident 2026-03-15-prod-hang
  why: On March 15 a request with no timeout hung against a degraded upstream.
       The worker pool filled, health checks still passed, and the API was
       effectively down for 30 minutes before anyone could tell why.
```

That text goes **back into the agent's context**, not into a dashboard you check
on Tuesday. The agent fixes both before you read the diff. Every rule carries who
wrote it and what it cost, because a warning that says "this caused the March 15
outage" gets fixed, and a warning that says `W0612` gets suppressed.

---

## Two layers, and you want both

| | Nature | Job |
|---|---|---|
| **MCP server** `astrict mcp` | Cooperative — the agent calls it | Tells the agent the rules **before** it writes, validates code in memory, explains any rule's history |
| **Hooks** `astrict hook …` | Mandatory — the harness runs them | Enforcement the agent cannot skip, rules it cannot edit, turns it cannot end dirty |

An MCP server on its own is another suggestion: a long session stops calling it.
Hooks on their own are a stick with no carrot — the agent gets blocked having
never been told the rules. Together they close the loop:

```
agent starts work in src/payments/
  └─ MCP: astrict_list_constraints  →  "money must be Decimal, HTTP needs timeout"
agent about to write a file
  └─ MCP: astrict_check_snippet     →  validated before it touches disk
agent writes anyway, violation slips through
  └─ hook: post-edit                →  violation + incident fed back, agent self-corrects
agent tries to delete the rule instead
  └─ hook: pre-edit                 →  blocked, told to request an expiring bypass
agent tries to end its turn dirty
  └─ hook: on-stop                  →  refused until the blocking violation is gone
```

Measured on this repo: `pre-edit` **27ms**, `post-edit` **96ms**, MCP tool calls
**0–38ms**. Fast enough that it never becomes the reason you turn it off.

---

## Real AST rules, not regex pretending to be AST

Astrict ships structural handlers built on tree-sitter. The difference is not
academic — here is the same rule both ways:

```yaml
# ❌ The obvious regex. Matches EVERY call, including compliant ones,
#    because the lookahead sits between two optional groups.
pattern: "requests\\.(get|post)\\([^)]*(?!timeout)[^)]*\\)"

# ✅ Structural. Either the keyword argument is in the argument list or it isn't.
pattern:
  type: ast
  handler: call_missing_kwarg
  args:
    callee: "requests\\.(get|post|put|patch|delete|head|request)"
    kwarg: "timeout"
```

The structural version also handles multi-line calls, and stays silent on
`requests.get(url, **opts)` because the timeout may well be in there. **When a
handler cannot prove a violation, it reports nothing.** False positives are how
static analysis tools get uninstalled.

| Handler | Catches |
|---|---|
| `call_missing_kwarg` | `requests.get(url)` with no `timeout=` |
| `assignment_type` | floats in money variables — including `x = 1.5; price = x`, `total = qty * rate`, `float(raw)`, `def charge(amount: float)`, `cents / 100` |
| `arg_matches_identifier` | PII identifiers passed into loggers |
| `hardcoded_literal` | secrets assigned as string literals |
| `sql_injection` | SQL built by concatenation or interpolation |
| `import_forbidden` / `call_forbidden` | banned modules and calls |
| `query` | raw tree-sitter S-expression escape hatch |

Because they are structural, these do **not** fire on the cases that make
name-matching linters unbearable:

```python
logger.info("password reset email sent")   # a string, not a leak
score = my_evaluator(data)                  # not eval()
API_KEY = os.environ["API_KEY"]             # not a hardcoded secret
API_KEY = "<your-key-here>"                 # a placeholder
latency_total = 1.5                         # milliseconds, not money
price = Decimal("10.99")                    # already correct
```

Every one of those is a test case in the shipped rule packs, and `astrict test`
runs them.

---

## Start from what you already have

Nobody writes AST YAML from scratch, and most teams' tribal knowledge is a thin
`CLAUDE.md` plus some incident threads. `astrict capture` reads those and
proposes rules:

```bash
astrict capture --from CLAUDE.md          # mine your existing rules file
astrict capture --text "$(cat postmortem.md)"   # a post-mortem or PR comment
astrict capture                            # interactive, from scratch
```

```
CLAUDE.md: 9 normative statement(s)

team.never-call-requests-get-requests  (HTTP calls must pass an explicit timeout)
  from: Never call `requests.get` or `requests.post` without a timeout. An untimed
        request took production down on 2026-03-15.
  handler: call_missing_kwarg   severity: WARN   layer: TEAM
    callee = (requests\.get|requests\.post)
    kwarg  = timeout
  ✓ verified against 4 generated case(s)
```

**Every proposal is verified before it is written.** Capture generates a
violating snippet and a compliant one from the rule's own arguments, runs the
rule against both, and discards it if it misses the violation or fires on the
compliant code — with the reason shown. A rule that can fail a build and has
never been run does not reach your repo.

It also mines provenance out of the prose: incident ids, dates, PR links, and
your git identity as the author. The `rationale` is the sentence you wrote,
verbatim, because that sentence *is* the tribal knowledge.

No LLM, no network, no API key. `--llm ollama` will put a local model on the
sentences the catalogue cannot place, and its output goes through the same
verification, so a hallucinated rule still cannot land.

Statements that are not statically checkable — "write clear commit messages" —
are reported as unplaced rather than turned into a rule that pretends to check
them.

---

## Rules that prove themselves

A rule that can fail a build and has never been tested is a liability. Declare
cases, and put your false-positive traps in `pass`:

```yaml
- metadata:
    id: "team.no-requests-without-timeout"
    author: "@senior-backend-dev"
    created: "2026-03-16"
    incident: "2026-03-15-prod-hang"
    decision_pr: "https://github.com/yourorg/repo/pull/1842"
    rationale: |
      A request with no timeout hung against a degraded upstream. The worker
      pool filled, health checks still passed, and the API was down for 30
      minutes before anyone could tell why.
    layer: TEAM
    severity: WARN
    pattern:
      type: ast
      handler: call_missing_kwarg
      args: { callee: "requests\\.(get|post)", kwarg: "timeout" }
    fix: "requests.get(url, timeout=10)"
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

```bash
astrict test       # rules must catch the bad AND spare the good
astrict validate   # BLOCK rules without test cases fail, on purpose
```

`validate` also rejects nested-quantifier regexes that could hang CI, because
one bad rule running across a monorepo is all it takes.

---

## Authority hierarchy

Rules are organised by who owns them, and ownership is enforced, not conventional.

| Layer | File | Owner | Default | Committed? |
|---|---|---|---|---|
| `GLOBAL` | `.astrict/global.yaml` | Security / platform | 🚫 BLOCK | yes, CODEOWNERS-protected |
| `TEAM` | `.astrict/team.yaml` | Tech lead | ⚠️ WARN | yes |
| `PERSONAL` | `.astrict/personal.yaml` | You | 💡 NUDGE | **git-ignored** |

Lower layers cannot override higher ones. `astrict agent install` adds
`.astrict/global.yaml @security-team` to CODEOWNERS, and the `pre-edit` hook
blocks edits to it outright — because when an agent is blocked by a linter,
deleting the rule is the shortest path to green, and agents find it.

Personal rules being git-ignored is the point: it is where you keep the nudges
nobody else should have to adopt. Your local scan and CI will differ, by design.

---

## Bypasses that expire

No silent `# noqa`. A bypass is structured, attributed and time-boxed:

```python
# astrict-ignore global.no-float-money expires=2026-12-15 owner=@lead reason="INC-412 hotfix"
```

`expires` and `reason` are mandatory; GLOBAL rules also require `owner`. Past the
date it stops suppressing and CI fails again on its own — no cleanup ticket, no
drift. A malformed bypass never silently suppresses; it reports itself.

Agents get `astrict_request_bypass`, which generates a compliant comment and
refuses to invent an owner — it tells the agent to ask you. That exists so a
genuinely blocked agent has a legitimate path instead of trying to edit
`.astrict/` and deadlocking against the tamper guard.

---

## Where Astrict fits next to the tools you already run

Astrict is **not** an AppSec scanner and does not try to be. Semgrep's rules are
better than anything shipped here, Semgrep Guardian already enforces them inside
Claude Code, and you should probably run it. Astrict covers the part no vendor
can write for you: **your** architecture decisions, **your** post-mortems,
**your** business invariants.

| | Semgrep / Guardian | SonarQube | Astrict |
|---|---|---|---|
| Security rule coverage | ✅ Best in class | ✅ Strong | ⚠️ A starter pack, not the point |
| Rule metadata | ✅ Arbitrary `metadata:` keys | ✅ Custom fields | ✅ First-class and **required** |
| Provenance in the violation | ⚠️ Possible, not enforced | ⚠️ Possible | ✅ Author + incident surfaced every time |
| Authority hierarchy | ❌ Flat | ❌ Flat | ✅ GLOBAL > TEAM > PERSONAL, non-overridable |
| Git-ignored personal rules | ❌ | ❌ | ✅ |
| Rule self-tests built in | ⚠️ Separate test files | ❌ | ✅ `test_cases` in the rule, `astrict test` |
| Expiring attributed bypasses | ❌ | ⚠️ Issue workflow | ✅ Enforced, auto-reverting |
| Agent hooks | ✅ Guardian, $10/seat | ❌ | ✅ Free, Apache-2.0 |
| Pre-flight constraint briefing for agents | ❌ | ❌ | ✅ `astrict_list_constraints` |
| Findings leave your machine | Reports to Semgrep cloud | Server | **Never** |

Semgrep rules *can* carry rationale in `metadata:` — plenty of teams do it. The
difference is that nothing makes them, nothing surfaces it at violation time,
and nothing ranks a security mandate above a personal preference. Astrict makes
provenance mandatory and authority structural.

---

## Honest limitations

- **Python is the only FULL-confidence language.** JS/TS are PARTIAL (capped at
  WARN); Go, Java, Rust, C/C++ are BASIC (capped at NUDGE) and need
  `pip install 'astrict[all-languages]'`. Severity is capped by detection
  confidence, automatically — Astrict will not block your build on a guess.
- **Hooks do not fire in every mode.** Claude Code's pipe mode (`claude -p`) and
  bare mode bypass hook infrastructure entirely, so fully autonomous runs get no
  hook protection. Put `astrict scan --diff` in CI as the backstop. Hooks are a
  fast feedback loop, not a security boundary.
- **Money-name detection is heuristic.** `order_total` is money, `latency_total`
  is milliseconds. Tune `exclude_target` rather than deleting the rule.
- **The tamper guard is local.** It stops an agent in your session; it does not
  stop a human with commit access. CODEOWNERS is the other half.
- **No cross-file or taint analysis.** Symbol tracking is intra-function. If you
  need dataflow, run Semgrep too.

---

## Commands

| Command | Purpose |
|---|---|
| `astrict init [--pack security\|fintech\|reliability]` | Create `.astrict/` |
| `astrict capture [--from F] [--text T] [--llm ollama]` | Turn prose into verified rules |
| `astrict scan [--file F] [--diff] [--format rich\|json\|sarif\|agent\|github]` | Scan |
| `astrict test` | Run rules against their own pass/fail cases |
| `astrict validate` | Check rule files, flag untested BLOCK rules and risky regexes |
| `astrict explain <rule-id>` | Full history of a rule |
| `astrict mcp` | Local stdio MCP server |
| `astrict hook pre-edit\|post-edit\|on-stop` | Agent lifecycle hooks |
| `astrict agent install [--all]` | Wire up Claude Code, Cursor, MCP, CODEOWNERS |
| `astrict agent status` | Show what's wired |
| `astrict audit --output report.json` | Compliance report |
| `astrict langs` | Language support and severity caps |

`--format sarif` puts findings in GitHub's Security tab, with the author,
incident and rationale in the `help.markdown` so reviewers read them in your
team's terms.

---

## CI

```yaml
- run: pip install astrict
- run: astrict test .                      # rules are sane
- run: astrict scan . --diff --base origin/main --format sarif > astrict.sarif
- uses: github/codeql-action/upload-sarif@v3
  with: { sarif_file: astrict.sarif }
```

Pre-commit:

```yaml
repos:
  - repo: https://github.com/saadparast/astrict
    rev: v2.1.0
    hooks: [{ id: astrict-scan }]
```

---

## Other agents

Anything that speaks MCP over stdio — Windsurf, Cline, Codex CLI, Zed:

```json
{ "mcpServers": { "astrict": { "command": "astrict", "args": ["mcp"] } } }
```

Full setup and tool reference: [AGENT_SETUP.md](AGENT_SETUP.md).

---

## License

Apache-2.0. The CLI, engine, rule packs, VS Code extension, MCP server and agent
hooks are free forever, so you can install it without asking legal.

---

<p align="center"><em>Every rule has an author. Every violation explains the history.<br>Every enforcement teaches the team.</em></p>
