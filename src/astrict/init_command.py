"""
Astrict Init — Project initialization.

Creates the .astrict/ directory with template rule files.
"""

from __future__ import annotations

from pathlib import Path

from rich.console import Console

PACKS_DIR = Path(__file__).parent / "packs"


def _read_pack(name: str) -> str:
    """Read a shipped rule pack. These are verified by `astrict test` in CI."""
    return (PACKS_DIR / name).read_text(encoding="utf-8")


def _global_rules(pack: str | None = None) -> str:
    """Build global.yaml from the security pack, plus an optional extra pack."""
    text = _read_pack("security.yaml")
    extra = {"fintech": "fintech.yaml", "gdpr": "gdpr.yaml"}.get((pack or "").lower())
    if extra and (PACKS_DIR / extra).is_file():
        body = _read_pack(extra).split("rules:", 1)
        if len(body) == 2:
            text = text.rstrip() + "\n" + body[1]
    return text



def init_project(
    project_path: Path,
    force: bool = False,
    console: Console | None = None,
    pack: str | None = None,
) -> None:
    """Initialize .astrict/ directory in a project.

    `pack` optionally folds an extra rule pack into global.yaml: "fintech"
    adds the Decimal-for-money and hashing rules.
    """
    console = console or Console()
    astrict_dir = project_path / ".astrict"

    if astrict_dir.exists() and not force:
        console.print(
            f"[yellow].astrict/ already exists.[/yellow] "
            f"Use --force to overwrite."
        )
        return

    astrict_dir.mkdir(parents=True, exist_ok=True)

    # Write global + team rules from the shipped packs.
    #
    # These used to be hand-written templates in this module, carrying the
    # deprecated regex `ai_pattern` rules. One of them contained an illegal
    # YAML escape (`\'` inside a double-quoted scalar), so `astrict init`
    # produced a global.yaml that could not be parsed at all — every GLOBAL
    # security rule silently absent from day one. The packs are the same files
    # `astrict test` runs in CI, so they cannot rot unnoticed again.
    (astrict_dir / "global.yaml").write_text(_global_rules(pack))
    (astrict_dir / "team.yaml").write_text(_read_pack("reliability.yaml"))
    # Write personal rules template
    (astrict_dir / "personal.yaml").write_text(_PERSONAL_TEMPLATE)

    # Ship a default ignore list. Running the stock packs against requests
    # 2.34.2 produced 119 findings, 114 of them calls in its own test suite —
    # literally correct, entirely noise. A new user whose first scan is a wall
    # of test-fixture findings concludes the tool is broken and stops.
    ignore_path = astrict_dir / "ignore"
    if not ignore_path.exists():
        ignore_path.write_text(_IGNORE_TEMPLATE)

    # Update .gitignore
    gitignore = project_path / ".gitignore"
    ignore_line = ".astrict/personal.yaml"
    if gitignore.exists():
        content = gitignore.read_text()
        if ignore_line not in content:
            with open(gitignore, "a") as f:
                f.write(f"\n# Astrict personal rules (private)\n{ignore_line}\n")
    else:
        gitignore.write_text(f"# Astrict personal rules (private)\n{ignore_line}\n")

    console.print(
        f"[green]✓[/green] Initialized .astrict/ in {project_path}\n"
        f"\n"
        f"  📁 .astrict/\n"
        f"  ├── global.yaml   [dim]# Security rules (BLOCK)[/dim]\n"
        f"  ├── team.yaml     [dim]# Tribal knowledge (WARN)[/dim]\n"
        f"  ├── personal.yaml [dim]# Your habits (NUDGE, git-ignored)[/dim]\n"
        f"  └── ignore        [dim]# Paths to skip (tests, vendor, generated)[/dim]\n"
        f"\n"
        f"  [bold]Next steps:[/bold]\n"
        f"  1. Edit .astrict/team.yaml with your team's rules\n"
        f"  2. Run [bold]astrict scan[/bold] to check your project\n"
        f"  3. Add rules from past incidents!\n"
    )


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

_GLOBAL_TEMPLATE = '''# =============================================================================
# ASTRICT GLOBAL RULES — Security & Compliance
# Maintained by: Security team
# Authority: Can BLOCK builds
# =============================================================================

rules:

  - metadata:
      id: "global.no-hardcoded-secrets"
      version: "1.0.0"
      author: "security@yourcompany.com"
      created: "2026-01-01"
      rationale: |
        Required by SOC 2, PCI-DSS, GDPR.
        Secrets in code = instant security audit failure.
      references:
        - "https://owasp.org/Top10/"
      tags: ["security", "secrets", "compliance"]
    layer: GLOBAL
    severity: BLOCK
    scope:
      include: ["**/*.py", "**/*.js", "**/*.ts"]
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "(?i)(api[_-]?key|secret[_-]?key|password|token)\\\\s*=\\\\s*[\\\\\\"\\''][A-Za-z0-9+/=]{8,}[\\\\\\"\\'']"
    message: |
      🚫 SECURITY: Hardcoded secret detected!
      Use environment variables or a secrets vault.

  - metadata:
      id: "global.no-eval"
      version: "1.0.0"
      author: "security@yourcompany.com"
      created: "2026-01-01"
      rationale: "eval()/exec() allows arbitrary code execution — #1 injection vector."
      tags: ["security", "injection"]
    layer: GLOBAL
    severity: BLOCK
    scope:
      include: ["**/*.py"]
    pattern:
      type: simple
      target: "eval"
    message: |
      🚫 SECURITY: eval()/exec() detected — code injection risk!
      Use ast.literal_eval() for safe parsing.

  - metadata:
      id: "global.no-pii-in-logs"
      version: "1.0.0"
      author: "security@yourcompany.com"
      created: "2026-01-01"
      rationale: "Logging PII violates GDPR and exposes user data."
      tags: ["security", "privacy", "gdpr"]
    layer: GLOBAL
    severity: BLOCK
    scope:
      include: ["**/*.py", "**/*.js", "**/*.ts"]
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "(?i)(log|print|console\\\\.log).*?(password|ssn|credit.?card)"
    message: |
      🚫 SECURITY: Possible PII in log output!
      Mask or remove sensitive data before logging.

  - metadata:
      id: "global.no-float-money"
      version: "1.0.0"
      author: "security@yourcompany.com"
      created: "2026-01-01"
      rationale: |
        Floating-point arithmetic causes rounding errors in financial
        calculations. $0.1 + $0.2 != $0.3 in float math.
        This is a common AI-generated code mistake.
      tags: ["security", "finance", "ai-safety"]
    layer: GLOBAL
    severity: BLOCK
    scope:
      include: ["**/*.py"]
    pattern:
      type: ai_pattern
      target_matches: "price|salary|balance|amount|total|cost|fee|payment|revenue"
      value_type: "float"
      ai_tool_patterns:
        - "(?i)(price|salary|balance|amount|total|cost|fee|payment)\\\\s*=\\\\s*\\\\d+\\\\.\\\\d+"
      correct_pattern: "from decimal import Decimal; price = Decimal('10.99')"
    message: |
      🚫 CRITICAL: Float used for financial value!
      Floating-point math causes rounding errors.
      $0.1 + $0.2 = $0.30000000000000004

      🤖 AI tools commonly generate this mistake.

      Fix: Use Decimal
        from decimal import Decimal
        price = Decimal("10.99")

  - metadata:
      id: "global.no-sql-concat"
      version: "1.0.0"
      author: "security@yourcompany.com"
      created: "2026-01-01"
      rationale: "String concatenation in SQL = SQL injection vulnerability."
      tags: ["security", "sql-injection"]
    layer: GLOBAL
    severity: BLOCK
    scope:
      include: ["**/*.py"]
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "(?i)(execute|cursor\\\\.execute)\\\\s*\\\\(\\\\s*f?[\\\\\\"\\''].*?(SELECT|INSERT|UPDATE|DELETE).*?\\\\+|\\\\{.*?\\\\}"
    message: |
      🚫 SECURITY: SQL string concatenation detected!
      This is a SQL injection vulnerability.

      Fix: Use parameterized queries
        cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
'''

_TEAM_TEMPLATE = '''# =============================================================================
# ASTRICT TEAM RULES — Tribal Knowledge & Culture
# Maintained by: Tech Lead
# Authority: WARN (can become BLOCK with justification)
# =============================================================================
# HOW TO ADD RULES:
# 1. After an incident: encode the lesson as a rule
# 2. After a team decision: encode the standard as a rule
# 3. Always include: author, rationale, incident/decision_pr
# =============================================================================

rules:

  # -------------------------------------------------------------------------
  # INCIDENT-DRIVEN RULES (born from production failures)
  # -------------------------------------------------------------------------

  - metadata:
      id: "team.no-requests-without-timeout"
      version: "1.0.0"
      author: "@your-senior-dev"
      created: "2026-01-01"
      rationale: |
        HTTP requests without timeout can hang indefinitely.
        Replace this with YOUR team's actual incident story.
        Example: "On 2024-03-15, a requests.get() without timeout
        hung for 30 minutes and took down production."
      incident: "YYYY-MM-DD-your-incident"
      decision_pr: "#000"
      previous_violations:
        - "PR #000 - describe what happened"
      tags: ["http", "timeout", "incident"]
    layer: TEAM
    severity: WARN
    scope:
      include: ["**/*.py"]
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "requests\\\\.(get|post|put|delete|patch|head)\\\\([^)]*(?!timeout)[^)]*\\\\)"
      correct_pattern: "requests.get(url, timeout=10)"
    message: |
      ⚠️ HTTP request without timeout detected!
      This can hang indefinitely and block workers.

      🤖 AI tools often omit timeout parameters.

      Fix: Always specify timeout
        requests.get(url, timeout=10)

  # -------------------------------------------------------------------------
  # DECISION-DRIVEN RULES (team standards)
  # -------------------------------------------------------------------------

  - metadata:
      id: "team.use-pathlib-not-os-path"
      version: "1.0.0"
      author: "@your-tech-lead"
      created: "2026-01-01"
      rationale: |
        Team decided to use pathlib over os.path.
        pathlib is more Pythonic, cross-platform, and chainable.
        Replace with your team's actual decision context.
      decision_pr: "#000"
      tags: ["python", "style", "decision"]
    layer: TEAM
    severity: WARN
    scope:
      include: ["**/*.py"]
    pattern:
      type: simple
      target: "os.path"
    message: |
      ⚠️ os.path detected — use pathlib instead
      Team standard (see decision PR).

      Fix:
        from pathlib import Path
        path = Path("dir") / "file.txt"

  # -------------------------------------------------------------------------
  # AI CODE SAFETY RULES (catch AI-generated mistakes)
  # -------------------------------------------------------------------------

  - metadata:
      id: "team.no-console-log-sensitive"
      version: "1.0.0"
      author: "@your-tech-lead"
      created: "2026-01-01"
      rationale: |
        AI coding tools frequently generate console.log() with
        sensitive data like passwords, tokens, and user info.
      tags: ["javascript", "security", "ai-safety"]
    layer: TEAM
    severity: WARN
    scope:
      include: ["**/*.js", "**/*.ts"]
    pattern:
      type: ai_pattern
      ai_tool_patterns:
        - "console\\\\.log\\\\(.*?(password|token|secret|key|auth|credential)"
      correct_pattern: "logger.info('User action completed', { userId: user.id })"
    message: |
      ⚠️ console.log() may leak sensitive data!
      Use a proper logger and filter sensitive fields.

      🤖 AI tools commonly generate this pattern.

      Fix: logger.info("Action completed", { userId: user.id })
'''

_PERSONAL_TEMPLATE = '''# =============================================================================
# ASTRICT — PERSONAL rules (NUDGE)
#
# Your own habits and reminders. This file is git-ignored, so nothing here is
# imposed on anyone else — that is the whole point of the layer.
# A PERSONAL rule can never override a TEAM or GLOBAL rule.
#
# Fastest way to add one is to describe it in words:
#
#   astrict capture . --layer PERSONAL --text "Never leave breakpoint() in code"
#
# capture verifies the rule against generated examples before writing it.
# Or uncomment the example below and write one by hand.
# =============================================================================

rules: []

# rules:
#   - metadata:
#       id: "personal.no-debugger"
#       version: "1.0.0"
#       author: "me"
#       created: "2026-01-01"
#       rationale: |
#         I keep committing breakpoint() and finding it in review.
#       layer: PERSONAL
#       severity: NUDGE
#       scope:
#         include: ["**/*.py"]
#         languages: ["python"]
#       pattern:
#         type: ast
#         handler: call_forbidden
#         args:
#           callee: "(breakpoint|pdb\\.set_trace)"
#       message: |
#         Debugger call left in the code.
#       fix: "Remove it before committing."
#       test_cases:
#         fail:
#           - |
#               breakpoint()
#         pass:
#           - |
#               # breakpoint() was removed here
'''


_IGNORE_TEMPLATE = """# Paths Astrict skips. One glob per line, # for comments.
# `**/` matches zero or more directories, so `**/*.py` also matches root files.

# Test code contains deliberately bad input: fake credentials, calls without
# timeouts, floats standing in for money. Scanning it produces findings that
# are technically correct and completely useless.
tests/**
test/**
t/**
testing/**
**/test_*.py
**/*_test.py
conftest.py

# Example and documentation code is written to be read, not run in
# production. It is full of placeholder credentials and deliberately terse
# calls. celery ships a Django settings.py in examples/ whose SECRET_KEY
# literally reads "This is not a secret, be sure to change this."
examples/**
example/**
samples/**
docs/**
doc/**

# Vendored and generated code is not yours to fix.
**/vendor/**
**/node_modules/**
**/migrations/**
**/*_pb2.py
"""
