"""
Astrict regression suite.

Every test here corresponds to a bug that actually shipped, or to a false
positive that would have got the tool uninstalled. The point is not coverage
percentage; it is that none of these can regress silently.
"""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from astrict.engine import Engine, glob_match
from astrict.loader import RuleLoader
from astrict.model import Severity
from astrict.parser import GrammarUnavailable, get_parser
from astrict.suppressions import parse_suppressions

REPO = Path(__file__).resolve().parents[1]
PACKS = REPO / "src" / "astrict" / "packs"


@pytest.fixture(scope="session")
def rules():
    loader = RuleLoader()
    out = []
    for pack in ("security.yaml", "fintech.yaml", "reliability.yaml"):
        out.extend(loader.load_file(PACKS / pack))
    assert out, "no rules loaded — packs missing from the distribution?"
    return out


def scan(code: str, rules, language="python", path="src/payments/x.py"):
    return Engine().scan_snippet(code, rules, language=language, virtual_path=path)


def rule_ids(result):
    return sorted({v.rule.id for v in result.violations})


# ---------------------------------------------------------------------------
# The parser must never fail silently
# ---------------------------------------------------------------------------

def test_parser_actually_loads_a_grammar():
    """2.0.0 imported `tree_sitter_languages`, which is not installable on
    modern Python. The ImportError was swallowed, so every scan reported zero
    violations and exited 0. A linter that silently passes is worse than none.
    """
    parsed = get_parser().parse_source("x = 1\n", "python")
    assert parsed.root_node.type == "module"
    assert not parsed.has_errors


def test_missing_grammar_raises_rather_than_returning_clean():
    with pytest.raises(GrammarUnavailable):
        get_parser().parse_source("x", "cobol")


def test_engine_surfaces_grammar_errors(tmp_path, rules):
    engine = Engine()
    engine.scan_snippet("x = 1", rules, language="cobol")
    assert engine.errors, "a broken environment must be reported, not reported clean"


# ---------------------------------------------------------------------------
# Glob scoping
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "path,pattern,expected",
    [
        ("main.py", "**/*.py", True),          # fnmatch said False — root files were skipped
        ("src/a/b.py", "**/*.py", True),
        ("a.js", "**/*.py", False),
        ("src/payments/x.py", "src/payments/**", True),
        ("src/other/x.py", "src/payments/**", False),
        ("snippet.py", "*.py", True),
    ],
)
def test_glob_semantics(path, pattern, expected):
    assert glob_match(path, pattern) is expected


# ---------------------------------------------------------------------------
# call_missing_kwarg — the rule the README got wrong
# ---------------------------------------------------------------------------

def test_timeout_rule_fires_on_missing_timeout(rules):
    r = scan("import requests\nrequests.get(url)\n", rules)
    assert "team.no-requests-without-timeout" in rule_ids(r)


def test_timeout_rule_silent_on_compliant_call(rules):
    """The 2.0.0 regex `requests\\.(get|post)\\([^)]*(?!timeout)[^)]*\\)`
    matched this too, because the lookahead sits between two optional groups.
    100% false positive rate on the flagship rule."""
    r = scan("import requests\nrequests.get(url, timeout=10)\n", rules)
    assert "team.no-requests-without-timeout" not in rule_ids(r)


def test_timeout_rule_handles_multiline_calls(rules):
    r = scan("import requests\nrequests.get(\n    url,\n    headers=h,\n)\n", rules)
    assert "team.no-requests-without-timeout" in rule_ids(r)


def test_timeout_rule_stays_quiet_on_unknown_kwargs(rules):
    """`**opts` may well carry timeout. Unprovable means no finding."""
    r = scan("import requests\nrequests.get(url, **opts)\n", rules)
    assert "team.no-requests-without-timeout" not in rule_ids(r)


# ---------------------------------------------------------------------------
# float-for-money — symbol tracking
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "code",
    [
        "price = 10.99",                                   # the only shape regex caught
        "rate = 1.5\ntotal_cost = quantity * rate",        # indirect
        "amount = float(raw)",                             # cast
        "def charge(amount: float):\n    return amount",   # annotation
        "subtotal = cents / 100",                          # true division
    ],
)
def test_float_money_catches_indirect_forms(rules, code):
    assert "global.no-float-money" in rule_ids(scan(code, rules))


@pytest.mark.parametrize(
    "code",
    [
        'from decimal import Decimal\nprice = Decimal("10.99")',
        "price = 10",
        "quantity = 2.5",
        'price = "10.99"',
        "latency_total = 1.5",            # `.*total.*` but milliseconds, not money
        "request_duration_total = 0.25",
    ],
)
def test_float_money_no_false_positives(rules, code):
    assert "global.no-float-money" not in rule_ids(scan(code, rules))


# ---------------------------------------------------------------------------
# PII in logs — the dominant regex false positive
# ---------------------------------------------------------------------------

def test_pii_rule_catches_identifier_arguments(rules):
    r = scan("import logging\nlogging.info(user.password)\n", rules)
    assert "global.no-pii-in-logs" in rule_ids(r)


@pytest.mark.parametrize(
    "code",
    [
        'import logging\nlogging.info("password reset email sent")',
        'import logging\nlogging.info("card_number rejected by validation")',
        'import logging\nlogging.info("ok", extra={"user_id": uid})',
    ],
)
def test_pii_rule_ignores_string_contents(rules, code):
    """A literal mentioning the word is not a leak. The regex flagged all of
    these, which is exactly how a security rule gets switched off."""
    assert "global.no-pii-in-logs" not in rule_ids(scan(code, rules))


# ---------------------------------------------------------------------------
# Secrets / eval / SQL
# ---------------------------------------------------------------------------

def test_secret_rule_catches_literal(rules):
    r = scan('API_KEY = "sk_live_51H8xQ2eZvKYlo2C9"', rules)
    assert "global.no-hardcoded-secrets" in rule_ids(r)


@pytest.mark.parametrize(
    "code",
    [
        'import os\nAPI_KEY = os.environ["API_KEY"]',
        "api_key = get_api_key()",
        'API_KEY = "<your-key-here>"',
        'password = ""',
    ],
)
def test_secret_rule_no_false_positives(rules, code):
    assert "global.no-hardcoded-secrets" not in rule_ids(scan(code, rules))


@pytest.mark.parametrize(
    "code,expected",
    [
        ("result = eval(user_input)", True),
        ("exec(payload)", True),
        ("score = my_evaluator(data)", False),   # substring matcher flagged this
        ('name = "eval"', False),
        ("# never use eval() here", False),
    ],
)
def test_eval_rule_is_structural(rules, code, expected):
    assert ("global.no-eval" in rule_ids(scan(code, rules))) is expected


@pytest.mark.parametrize(
    "code,expected",
    [
        ('cursor.execute("SELECT * FROM t WHERE id = " + uid)', True),
        ('cursor.execute(f"SELECT * FROM t WHERE id = {uid}")', True),
        ('cursor.execute("SELECT * FROM t WHERE id = %s", (uid,))', False),
        ('path = "/tmp/" + name', False),
    ],
)
def test_sql_rule(rules, code, expected):
    assert ("global.no-sql-concat" in rule_ids(scan(code, rules))) is expected


# ---------------------------------------------------------------------------
# Broken files must not produce findings
# ---------------------------------------------------------------------------

def test_unparseable_file_yields_no_structural_findings(rules):
    """Agents save half-written files constantly. Guessing on a broken tree is
    how false positives land in someone's commit hook."""
    r = scan("def charge(\n    price = 10.99\n", rules)
    assert not r.violations


# ---------------------------------------------------------------------------
# Expiring bypasses
# ---------------------------------------------------------------------------

def test_valid_bypass_suppresses(rules):
    code = (
        '# astrict-ignore global.no-float-money expires=2099-01-01 owner=@lead reason="INC-412"\n'
        "price = 10.99\n"
    )
    assert "global.no-float-money" not in rule_ids(scan(code, rules))


def test_expired_bypass_does_not_suppress(rules):
    code = (
        '# astrict-ignore global.no-float-money expires=2020-01-01 owner=@lead reason="old"\n'
        "price = 10.99\n"
    )
    assert "global.no-float-money" in rule_ids(scan(code, rules))


def test_bypass_without_expiry_is_rejected():
    sups = parse_suppressions('# astrict-ignore global.x reason="forever"\n')
    assert sups and not sups[0].valid and "expires" in sups[0].problem


def test_global_bypass_requires_owner():
    from astrict.model import Layer

    sups = parse_suppressions(
        '# astrict-ignore global.x expires=2099-01-01 reason="r"\n',
        layer_of=lambda rid: Layer.GLOBAL,
    )
    assert sups and not sups[0].valid and "owner" in sups[0].problem


# ---------------------------------------------------------------------------
# Rules must pass their own declared test cases
# ---------------------------------------------------------------------------

def test_every_shipped_rule_passes_its_own_cases(rules):
    engine = Engine()
    failures = []
    for rule in rules:
        cases = rule.test_cases or {}
        language = (rule.scope.languages or ["python"])[0]
        for snippet in cases.get("fail", []):
            if not engine.scan_snippet(snippet, [rule], language=language).violations:
                failures.append(f"{rule.id}: missed {snippet!r}")
        for snippet in cases.get("pass", []):
            if engine.scan_snippet(snippet, [rule], language=language).violations:
                failures.append(f"{rule.id}: FALSE POSITIVE on {snippet!r}")
    assert not failures, "\n".join(failures)


def test_block_rules_declare_test_cases(rules):
    missing = [r.id for r in rules if r.severity == Severity.BLOCK and not r.test_cases]
    assert not missing, f"BLOCK rules without self-tests: {missing}"


# ---------------------------------------------------------------------------
# MCP protocol
# ---------------------------------------------------------------------------

def test_mcp_handshake_and_tool_call(tmp_path):
    """Exercises the real stdio contract, including that stdout stays pure
    JSON — one stray print and every MCP client drops the server."""
    (tmp_path / ".astrict").mkdir()
    (tmp_path / ".astrict" / "global.yaml").write_text(
        (PACKS / "fintech.yaml").read_text()
    )
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "astrict_check_snippet",
                    "arguments": {"code": "price = 10.99", "language": "python",
                                  "intended_path": "src/pay.py"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "nope", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "mcp"],
        input="".join(json.dumps(r) + "\n" for r in reqs),
        capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    assert proc.returncode == 0
    msgs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {m.get("id"): m for m in msgs}

    assert by_id[1]["result"]["protocolVersion"] == "2025-06-18"
    names = {t["name"] for t in by_id[2]["result"]["tools"]}
    assert {"astrict_check_snippet", "astrict_list_constraints",
            "astrict_scan_file", "astrict_scan_diff",
            "astrict_explain_rule", "astrict_request_bypass"} <= names
    assert "no-float-money" in by_id[3]["result"]["content"][0]["text"]
    assert by_id[3]["result"]["structuredContent"]["violations"]
    assert by_id[4]["error"]["code"] == -32602


def test_notifications_get_no_response(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "mcp"],
        input=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n",
        capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    assert proc.stdout.strip() == "", "notifications must not be answered"


# ---------------------------------------------------------------------------
# Hooks
# ---------------------------------------------------------------------------

def test_tamper_guard_blocks_global_rule_edits(tmp_path):
    (tmp_path / ".astrict").mkdir()
    (tmp_path / ".astrict" / "global.yaml").write_text("rules: []\n")
    event = {"cwd": str(tmp_path),
             "tool_input": {"file_path": str(tmp_path / ".astrict" / "global.yaml")}}
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "hook", "pre-edit"],
        input=json.dumps(event), capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    assert proc.returncode == 2
    assert "BLOCKED" in proc.stderr


def test_tamper_guard_allows_normal_files(tmp_path):
    (tmp_path / ".astrict").mkdir()
    (tmp_path / ".astrict" / "global.yaml").write_text("rules: []\n")
    target = tmp_path / "app.py"
    target.write_text("x = 1\n")
    event = {"cwd": str(tmp_path), "tool_input": {"file_path": str(target)}}
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "hook", "pre-edit"],
        input=json.dumps(event), capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    assert proc.returncode == 0


def test_hook_stderr_has_no_server_chatter(tmp_path):
    """Hook stderr is fed verbatim into the agent's context, so diagnostics
    there are wasted tokens at best and confusing at worst."""
    (tmp_path / ".astrict").mkdir()
    (tmp_path / ".astrict" / "global.yaml").write_text((PACKS / "fintech.yaml").read_text())
    target = tmp_path / "ok.py"
    target.write_text("from decimal import Decimal\nprice = Decimal('1.00')\n")
    event = {"cwd": str(tmp_path), "tool_input": {"file_path": str(target)}}
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "hook", "post-edit"],
        input=json.dumps(event), capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    assert proc.returncode == 0
    assert "astrict-mcp" not in proc.stderr


def test_hook_survives_garbage_payload(tmp_path):
    for payload in ("", "not json", "[]", "{}"):
        proc = subprocess.run(
            [sys.executable, "-m", "astrict", "hook", "pre-edit"],
            input=payload, capture_output=True, text=True, timeout=120, cwd=tmp_path,
        )
        assert proc.returncode == 0, f"wedged on payload {payload!r}"


def test_install_is_idempotent_and_merge_safe(tmp_path):
    from astrict.hooks import install

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({
        "permissions": {"allow": ["Bash(ls:*)"]},
        "hooks": {"PostToolUse": [
            {"matcher": "Write", "hooks": [{"type": "command", "command": "my-formatter"}]}
        ]},
    }))

    install(tmp_path)
    install(tmp_path)  # twice — must not duplicate

    data = json.loads(settings.read_text())
    cmds = [h["command"] for e in data["hooks"]["PostToolUse"] for h in e["hooks"]]
    assert sum("astrict hook" in c for c in cmds) == 1
    assert "my-formatter" in cmds
    assert "permissions" in data, "unrelated user settings must survive"


# ---------------------------------------------------------------------------
# SARIF
# ---------------------------------------------------------------------------

def test_sarif_is_wellformed_and_keeps_attribution(rules):
    from astrict.sarif import build_sarif

    result = Engine().scan_snippet("price = 10.99", rules, virtual_path="src/pay.py")
    doc = build_sarif(result, ".")
    assert doc["version"] == "2.1.0"
    run = doc["runs"][0]
    assert run["tool"]["driver"]["name"] == "Astrict"
    assert run["results"], "expected at least one result"
    assert run["results"][0]["level"] in ("error", "warning", "note")
    assert "Rule author" in run["tool"]["driver"]["rules"][0]["help"]["markdown"]
    assert "partialFingerprints" in run["results"][0]


# ---------------------------------------------------------------------------
# Distribution integrity — the 2.0.0 failure
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not list(REPO.glob("dist/*.whl")), reason="run `python -m build` first"
)
def test_wheel_contains_source_and_no_venv():
    wheel = sorted(REPO.glob("dist/*.whl"))[-1]
    names = zipfile.ZipFile(wheel).namelist()
    modules = [n for n in names if n.startswith("astrict/") and n.endswith(".py")]
    assert len(modules) > 10, f"wheel ships no code: {names}"
    assert any(n.endswith("packs/security.yaml") for n in names), "rule packs missing"
    assert not any("venv/" in n for n in names)


# ---------------------------------------------------------------------------
# astrict capture
# ---------------------------------------------------------------------------

CLAUDE_MD = """# Rules

## Style
- Write clear commit messages in the imperative mood.

## Money
- **Never use float for money.** All prices and balances must use `Decimal`.

## Networking
- Never call `requests.get` or `requests.post` without a timeout. Took prod
  down on 2026-03-15. See https://github.com/acme/api/pull/1842
- Always pass `region_name` to `boto3.client`.

## Security
- Do not use `eval` or `exec` anywhere.
- Never import `pickle`.
- Never log passwords, ssn or credit_card values.
"""


def test_capture_extracts_only_normative_statements():
    from astrict.capture import extract_statements

    sts = extract_statements(CLAUDE_MD, source="CLAUDE.md")
    texts = " | ".join(s.text for s in sts)
    assert "float for money" in texts
    assert "requests.get" in texts
    # Headings and fenced code are not statements.
    assert not any(s.text.startswith("#") for s in sts)
    # Stray emphasis markers must not survive sentence splitting.
    assert "**" not in texts


def test_capture_mines_provenance_from_prose():
    from astrict.capture import extract_provenance

    prov = extract_provenance(
        "Postmortem INC-412: on 2026-03-15 the API hung. Cost us about $50k. "
        "See https://github.com/acme/api/pull/1842"
    )
    assert prov["incident"] == "INC-412"
    assert prov["incident_date"] == "2026-03-15"
    assert prov["decision_pr"].endswith("/pull/1842")
    assert "50k" in prov["cost"]


def test_capture_proposes_the_right_handlers():
    from astrict.capture import extract_statements, propose

    cands = propose(extract_statements(CLAUDE_MD, source="CLAUDE.md"))
    handlers = {c.template.handler for c in cands}
    assert {
        "assignment_type",
        "call_missing_kwarg",
        "call_forbidden",
        "import_forbidden",
        "arg_matches_identifier",
    } <= handlers


def test_capture_never_seeds_a_name_slot_from_backticks():
    """Regression: "all prices must use `Decimal`" seeded target=`Decimal`,
    producing a rule that watched variables named "decimal" and ignored
    `price`. The generated tests inherited the same mistake, so it verified
    cleanly while being semantically wrong — the one failure mode
    self-verification cannot catch by itself."""
    from astrict.capture import extract_statements, propose

    stmt = extract_statements(
        "- Never use float for money. All prices and balances must use `Decimal`.",
        source="t",
    )
    cands = [c for c in propose(stmt) if c.template.handler == "assignment_type"]
    assert cands, "expected the money template to match"
    target = cands[0].args["target"]
    assert "Decimal" not in target
    assert "price" in target


def test_capture_splits_callee_from_kwarg_by_shape():
    """Regression: "Always pass `region_name` to `boto3.client`" swept both
    tokens into callee, producing a rule that matched neither."""
    from astrict.capture import extract_statements, propose

    stmt = extract_statements(
        "- Always pass `region_name` to `boto3.client`.", source="t"
    )
    cands = [c for c in propose(stmt) if c.template.handler == "call_missing_kwarg"]
    assert cands
    args = cands[0].args
    assert args["kwarg"] == "region_name"
    assert "boto3" in args["callee"] and "region_name" not in args["callee"]


def test_captured_rules_verify_and_then_actually_fire():
    """End to end: prose in, verified rule out, and the rule catches real code."""
    from astrict.capture import (
        extract_statements, propose, render_rule, verify_rule_yaml,
        load_rules_from_yaml,
    )

    cands = propose(extract_statements(CLAUDE_MD, source="CLAUDE.md"))
    verified = []
    for cand in cands:
        rule_yaml = render_rule(
            cand, layer="TEAM", severity=cand.template.default_severity,
            author="@tester",
        )
        verdict = verify_rule_yaml(rule_yaml)
        if verdict.ok:
            verified.append(load_rules_from_yaml("rules:\n" + rule_yaml)[0])

    assert len(verified) >= 5, f"only {len(verified)} rules verified"

    engine = Engine()
    bad = (
        "import pickle\n"
        "import requests\n"
        'API_KEY = "sk_live_51H8xQ2eZvKYlo2C9"\n'
        "price = 10.99\n"
        "requests.get(url)\n"
        "x = eval(src)\n"
    )
    hits = {v.rule.id for v in engine.scan_snippet(bad, verified, virtual_path="src/a.py").violations}
    assert len(hits) >= 4, f"captured rules only caught {hits}"

    good = (
        "import json\n"
        "import os\n"
        "import requests\n"
        "from decimal import Decimal\n"
        'API_KEY = os.environ["API_KEY"]\n'
        'price = Decimal("10.99")\n'
        "requests.get(url, timeout=10)\n"
        "latency_total = 1.5\n"
    )
    clean = engine.scan_snippet(good, verified, virtual_path="src/a.py").violations
    assert not clean, f"captured rules false-positived on {[v.rule.id for v in clean]}"


def test_capture_rejects_a_rule_that_cannot_catch_itself():
    """A deliberately broken rule must be refused, not written."""
    from astrict.capture import verify_rule_yaml

    broken = """
  - metadata:
      id: "team.broken"
      author: "@t"
      created: "2026-01-01"
      layer: TEAM
      severity: WARN
      scope:
        include: ["**/*.py"]
        languages: ["python"]
      pattern:
        type: ast
        handler: call_forbidden
        args:
          callee: "this_function_does_not_appear"
      message: "nope"
      test_cases:
        fail:
          - |
            result = something_else(1)
"""
    verdict = verify_rule_yaml(broken)
    assert not verdict.ok
    assert "missed" in verdict.reason


def test_capture_rejects_a_rule_with_no_failing_example():
    from astrict.capture import verify_rule_yaml

    no_tests = """
  - metadata:
      id: "team.untested"
      author: "@t"
      created: "2026-01-01"
      layer: TEAM
      severity: WARN
      pattern:
        type: ast
        handler: call_forbidden
        args: { callee: "eval" }
      message: "x"
"""
    verdict = verify_rule_yaml(no_tests)
    assert not verdict.ok
    assert "unproven" in verdict.reason


def test_concretize_builds_a_usable_sample_from_a_regex():
    from astrict.templates import concretize

    assert concretize(r"requests\.(get|post)") == "requests.get"
    assert concretize(r"(eval|exec)") == "eval"
    assert concretize(r"(?i).*(price|amount).*") == "price"


def test_capture_cli_writes_verified_rules(tmp_path):
    (tmp_path / "CLAUDE.md").write_text(CLAUDE_MD)
    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "capture", ".", "--from", "CLAUDE.md",
         "--yes", "--author", "@tester"],
        capture_output=True, text=True, timeout=180, cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    written = tmp_path / ".astrict" / "team.yaml"
    assert written.is_file()
    body = written.read_text()
    assert "handler: assignment_type" in body
    assert "test_cases:" in body
    assert "@tester" in body

    # And the file it produced must pass the rule self-test command.
    check = subprocess.run(
        [sys.executable, "-m", "astrict", "test", "."],
        capture_output=True, text=True, timeout=180, cwd=tmp_path,
    )
    assert check.returncode == 0, check.stdout
    assert "0 failed" in check.stdout


def test_capture_append_preserves_existing_file(tmp_path):
    from astrict.capture import append_rule

    target = tmp_path / ".astrict" / "team.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        "# My hand-written header comment\nrules:\n  - metadata:\n      id: \"team.mine\"\n"
    )
    append_rule(target, '\n  - metadata:\n      id: "team.new"\n')
    body = target.read_text()
    assert "My hand-written header comment" in body
    assert "team.mine" in body and "team.new" in body


# ---------------------------------------------------------------------------
# init must produce rules that actually load  (found on Windows, 28 Nov 2026)
# ---------------------------------------------------------------------------

def test_init_produces_parseable_rules(tmp_path):
    """`astrict init` shipped a global.yaml containing `\\'` inside a
    double-quoted YAML scalar — an illegal escape. The whole file failed to
    parse, so every GLOBAL security rule was silently absent from the moment a
    user ran init. The templates are now the same packs CI tests."""
    from astrict.init_command import init_project
    from astrict.loader import RuleLoader

    init_project(tmp_path)
    loader = RuleLoader()
    rules = loader.load_project(tmp_path)
    assert not loader.load_errors, f"init produced unparseable rules: {loader.load_errors}"
    assert len(rules) >= 5
    ids = {r.id for r in rules}
    assert any(i.startswith("global.") for i in ids), ids
    assert any(i.startswith("team.") for i in ids), ids


def test_init_rules_are_all_valid_and_self_testing(tmp_path):
    from astrict.init_command import init_project
    from astrict.loader import RuleLoader, RuleValidator

    init_project(tmp_path)
    loader = RuleLoader()
    rules = loader.load_project(tmp_path)
    validator = RuleValidator()
    issues = [i for r in rules for i in validator.validate(r)]
    assert not issues, issues

    engine = Engine()
    for rule in rules:
        lang = (rule.scope.languages or ["python"])[0]
        for snippet in (rule.test_cases or {}).get("fail", []):
            assert engine.scan_snippet(snippet, [rule], language=lang).violations, \
                f"{rule.id} missed its own failing case"
        for snippet in (rule.test_cases or {}).get("pass", []):
            assert not engine.scan_snippet(snippet, [rule], language=lang).violations, \
                f"{rule.id} false-positived on its own passing case"


def test_init_writes_an_ignore_file(tmp_path):
    from astrict.init_command import init_project

    init_project(tmp_path)
    ignore = tmp_path / ".astrict" / "ignore"
    assert ignore.is_file()
    body = ignore.read_text()
    assert "tests/**" in body


def test_unparseable_rule_file_never_reports_a_clean_scan(tmp_path):
    """The dangerous one. A rule file that fails to parse used to disappear
    from the run while the report still said "No violations found" and exited
    0 — a broken GLOBAL policy file silently becoming a green build."""
    (tmp_path / ".astrict").mkdir()
    (tmp_path / ".astrict" / "global.yaml").write_text(
        'rules:\n'
        '  - metadata:\n'
        '      id: "global.broken"\n'
        '      author: "x"\n'
        '      layer: GLOBAL\n'
        '      severity: BLOCK\n'
        '    pattern:\n'
        '      type: regex\n'
        '      ai_tool_patterns:\n'
        '        - "bad \\\' escape"\n'
        '    message: "x"\n'
    )
    (tmp_path / "a.py").write_text("x = 1\n")

    proc = subprocess.run(
        [sys.executable, "-m", "astrict", "scan", "."],
        capture_output=True, text=True, timeout=180, cwd=tmp_path,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 2, f"expected exit 2, got {proc.returncode}:\n{combined}"
    assert "No violations found" not in proc.stdout
    assert "failed to parse" in combined or "could not be parsed" in combined


def test_loader_records_load_errors(tmp_path):
    from astrict.loader import RuleLoader

    bad = tmp_path / "bad.yaml"
    bad.write_text('rules:\n  - metadata:\n      id: "x"\n    pattern: "a \\\' b"\n')
    loader = RuleLoader()
    loader.load_file(bad)
    assert loader.load_errors
    assert str(bad) in loader.load_errors[0][0]


# ---------------------------------------------------------------------------
# False positives found by scanning real projects (28 Nov 2026)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "code,why",
    [
        # stripe-python: a sentinel whose value is its own name.
        ('API_KEY_SERIALIZATION_CONSTANT = "API_KEY_SERIALIZATION_CONSTANT"',
         "value equals the identifier"),
        # celery: bytes literal kept its `b` prefix and dodged the placeholder list.
        ('KEYPASSWORD = b"samplepassword"', "b-prefixed placeholder"),
        # sqlalchemy: "token" means a parser token far more often than a credential.
        ('_DEFAULT_TOKEN = "_sa_default"', "parser token"),
        ('_UNICODE_TOKEN = "dbapiunicode"', "parser token"),
        ('_RELATIONSHIP_TOKEN = "relationship"', "parser token"),
        # stripe publishes sk_test_ as its own non-production prefix.
        ('api_key = "sk_test_iter_forwards_options"', "vendor test credential"),
    ],
)
def test_secret_rule_real_world_false_positives(rules, code, why):
    assert "global.no-hardcoded-secrets" not in rule_ids(scan(code, rules)), why


def test_secret_rule_still_catches_real_secrets(rules):
    for code in (
        'API_KEY = "sk_live_51H8xQ2eZvKYlo2C9abcd"',
        'db_password = "Hunter2Hunter2!"',
        'access_token = "ghp_A1b2C3d4E5f6G7h8I9j0"',
    ):
        assert "global.no-hardcoded-secrets" in rule_ids(scan(code, rules)), code


@pytest.mark.parametrize(
    "code",
    [
        "sleep_amount = 1.5",          # celery: a backoff duration, not money
        "retry_interval_total = 0.5",
        "wait_amount = 2.0",
    ],
)
def test_money_rule_ignores_duration_names(rules, code):
    assert "global.no-float-money" not in rule_ids(scan(code, rules))
