"""
Rule templates — the bridge from "a sentence a senior engineer said" to a
tested AST rule.

Nobody writes AST YAML from scratch, so `astrict capture` works by matching
prose against this catalogue. Each template knows three things:

1. **What prose means it.** Keyword and phrase patterns, scored.
2. **Which handler implements it**, and what arguments it needs.
3. **How to test itself.** Given filled-in arguments, a template generates
   both a violating and a compliant snippet. This is the part that matters:
   a captured rule is only written to disk after it has caught its own bad
   snippet and spared its own good one. A rule that cannot pass that is a
   guess, and guesses that can fail a build are how linters get uninstalled.

The generic templates at the end of the catalogue are deliberately boring:
"never call X", "never import X". Those cover most of what is actually written
in a CLAUDE.md, and they are the ones that generate reliably.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional


# ---------------------------------------------------------------------------
# Turning a rule's regex into a concrete code sample
# ---------------------------------------------------------------------------

def concretize(pattern: str) -> str:
    """Produce one representative literal from a simple regex.

    Rule arguments are patterns (`requests\\.(get|post)`), but a test snippet
    needs a real call (`requests.get`). This walks the pattern and picks the
    first alternative in each group, which is good enough for every shape the
    catalogue generates.
    """
    if not pattern:
        return ""
    s = pattern
    # Drop inline flags, anchors and the `.*` wrappers used for substring match.
    s = re.sub(r"\(\?[a-zA-Z]+\)", "", s)
    s = s.strip("^$")
    s = re.sub(r"^\.\*", "", s)
    s = re.sub(r"\.\*$", "", s)

    # Collapse groups to their first alternative, innermost first.
    for _ in range(12):
        new = re.sub(
            r"\((?:\?:)?([^()|]*)(?:\|[^()]*)?\)",
            lambda m: m.group(1),
            s,
        )
        if new == s:
            break
        s = new

    # Remove quantifiers and character classes left behind.
    s = re.sub(r"\[[^\]]*\]\??[*+?]?", "x", s)
    s = re.sub(r"[*+?]", "", s)
    s = s.replace("\\.", ".").replace("\\_", "_").replace("\\-", "-")
    s = s.replace("\\d", "1").replace("\\w", "x").replace("\\s", " ")
    s = s.replace("\\", "")
    s = s.strip("._-")
    return s


@dataclass
class Slot:
    """One argument the template needs from the user."""

    name: str
    prompt: str
    example: str = ""
    default: str = ""
    required: bool = True
    # Turn a plain answer into the regex the handler expects.
    transform: Optional[Callable[[str], str]] = None

    def finalize(self, raw: str) -> str:
        value = (raw or self.default).strip()
        if self.transform and value:
            return self.transform(value)
        return value


def _alternation(raw: str) -> str:
    """`eval, exec` or `eval exec` -> `(eval|exec)`; a lone name stays plain."""
    parts = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
    if len(parts) <= 1:
        return re.escape(parts[0]) if parts else ""
    return "(" + "|".join(re.escape(p) for p in parts) + ")"


def _callee_alternation(raw: str) -> str:
    """Same, but keeps dots meaningful: `requests.get, requests.post`."""
    parts = [p.strip().rstrip("()") for p in re.split(r"[,\s]+", raw) if p.strip()]
    if not parts:
        return ""
    escaped = [re.escape(p) for p in parts]
    return escaped[0] if len(escaped) == 1 else "(" + "|".join(escaped) + ")"


def _substring_alternation(raw: str) -> str:
    """Variable-name matching: `price, amount` -> `(?i).*(price|amount).*`"""
    parts = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
    if not parts:
        return ""
    inner = "|".join(re.escape(p) for p in parts)
    return f"(?i).*({inner}).*"


@dataclass
class RuleTemplate:
    slug: str
    title: str
    handler: str
    slots: list[Slot]
    # Prose matching
    keywords: list[str] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=lambda: ["python"])
    include: list[str] = field(default_factory=lambda: ["**/*.py"])
    default_severity: str = "WARN"
    default_message: str = ""
    default_fix: str = ""
    # Build (failing, passing) snippets from resolved args.
    make_tests: Optional[Callable[[dict], tuple[list[str], list[str]]]] = None
    extra_args: dict = field(default_factory=dict)

    def score(self, text: str) -> int:
        """How strongly this template matches a sentence."""
        low = text.lower()
        score = 0
        for phrase in self.phrases:
            if re.search(phrase, low):
                score += 5
        for kw in self.keywords:
            if re.search(rf"\b{re.escape(kw)}\b", low):
                score += 2
        return score

    def tests_for(self, args: dict) -> tuple[list[str], list[str]]:
        if self.make_tests is None:
            return [], []
        try:
            return self.make_tests(args)
        except Exception:
            return [], []


# ---------------------------------------------------------------------------
# Test-snippet builders
# ---------------------------------------------------------------------------

def _tests_missing_kwarg(args: dict) -> tuple[list[str], list[str]]:
    callee = concretize(args.get("callee", "")) or "requests.get"
    kwarg = args.get("kwarg", "timeout")
    root = callee.split(".")[0]
    imp = f"import {root}\n" if root and root.isidentifier() else ""
    fail = [
        f"{imp}{callee}(url)",
        f"{imp}{callee}(\n    url,\n    headers=h,\n)",
    ]
    ok = [
        f"{imp}{callee}(url, {kwarg}=10)",
        # Unknown kwargs must not be flagged: the value may be in there.
        f"{imp}{callee}(url, **opts)",
    ]
    return fail, ok


def _tests_float_money(args: dict) -> tuple[list[str], list[str]]:
    name = concretize(args.get("target", "")) or "price"
    if not name.isidentifier():
        name = "price"
    fail = [
        f"{name} = 10.99",
        f"rate = 1.5\n{name} = quantity * rate",
        f"{name} = float(raw)",
    ]
    ok = [
        f'from decimal import Decimal\n{name} = Decimal("10.99")',
        f"{name} = 10",
        f'{name} = "10.99"',
        "latency_total = 1.5",
    ]
    return fail, ok


def _tests_forbidden_call(args: dict) -> tuple[list[str], list[str]]:
    callee = concretize(args.get("callee", "")) or "eval"
    root = callee.split(".")[0]
    imp = f"import {root}\n" if "." in callee and root.isidentifier() else ""
    leaf = callee.split(".")[-1]
    fail = [f"{imp}result = {callee}(value)"]
    ok = [
        # A comment and a string must never trigger a structural rule.
        f"# do not use {leaf}() here",
        f'name = "{leaf}"',
        f"result = my_{leaf}uator(value)" if leaf.isidentifier() else "x = 1",
    ]
    return fail, ok


def _tests_forbidden_import(args: dict) -> tuple[list[str], list[str]]:
    module = concretize(args.get("module", "")) or "pickle"
    fail = [f"import {module}", f"from {module} import loads"]
    ok = ["import json", f'name = "{module}"']
    return fail, ok


def _tests_pii_in_logs(args: dict) -> tuple[list[str], list[str]]:
    callee = concretize(args.get("callee", "")) or "logging.info"
    field_name = concretize(args.get("pattern", "")) or "password"
    if not field_name.isidentifier():
        field_name = "password"
    root = callee.split(".")[0]
    imp = f"import {root}\n" if "." in callee and root.isidentifier() else ""
    fail = [f"{imp}{callee}(user.{field_name})", f"{imp}{callee}({field_name})"]
    ok = [
        # The dominant false positive: the word inside a string literal.
        f'{imp}{callee}("{field_name} reset email sent")',
        f'{imp}{callee}("ok", extra={{"user_id": uid}})',
    ]
    return fail, ok


def _tests_hardcoded_literal(args: dict) -> tuple[list[str], list[str]]:
    name = concretize(args.get("target", "")) or "api_key"
    if not name.isidentifier():
        name = "api_key"
    fail = [f'{name} = "sk_live_51H8xQ2eZvKYlo2C9abcd"']
    ok = [
        f'import os\n{name} = os.environ["{name.upper()}"]',
        f"{name} = get_{name}()",
        f'{name} = "<your-value-here>"',
        f'{name} = ""',
    ]
    return fail, ok


def _tests_sql(args: dict) -> tuple[list[str], list[str]]:
    fail = [
        'cursor.execute("SELECT * FROM users WHERE id = " + uid)',
        'cursor.execute(f"SELECT * FROM users WHERE id = {uid}")',
    ]
    ok = [
        'cursor.execute("SELECT * FROM users WHERE id = %s", (uid,))',
        'path = "/tmp/" + name',
    ]
    return fail, ok


# ---------------------------------------------------------------------------
# The catalogue
# ---------------------------------------------------------------------------

CATALOG: list[RuleTemplate] = [
    RuleTemplate(
        slug="require-timeout",
        title="HTTP calls must pass an explicit timeout",
        handler="call_missing_kwarg",
        phrases=[r"with(out)? (a )?timeout", r"never hang", r"hung", r"always set a timeout"],
        keywords=["timeout", "requests", "http", "hang", "hung", "upstream", "retry"],
        slots=[
            Slot("callee", "Which calls must carry it?",
                 example="requests.get, requests.post", transform=_callee_alternation,
                 default="requests.get, requests.post, requests.put, requests.patch, requests.delete"),
            Slot("kwarg", "Which keyword argument is required?", example="timeout", default="timeout"),
        ],
        default_severity="WARN",
        default_message="HTTP request without an explicit timeout.",
        default_fix="requests.get(url, timeout=10)",
        make_tests=_tests_missing_kwarg,
    ),
    RuleTemplate(
        slug="require-kwarg",
        title="A specific call must always pass a specific keyword argument",
        handler="call_missing_kwarg",
        phrases=[r"must (always )?(pass|specify|set|include)", r"always pass"],
        keywords=["keyword", "argument", "kwarg", "parameter", "specify", "explicit"],
        slots=[
            Slot("callee", "Which function(s)? (comma-separated, or a regex)",
                 example="boto3.client", transform=_callee_alternation),
            Slot("kwarg", "Which keyword argument is required?", example="region_name"),
        ],
        make_tests=_tests_missing_kwarg,
    ),
    RuleTemplate(
        slug="no-float-money",
        title="Money must use Decimal, never float",
        handler="assignment_type",
        phrases=[r"decimal", r"float.*(money|currency|price|amount)",
                 r"(money|currency|price|amount).*float", r"rounding error"],
        keywords=["money", "decimal", "float", "currency", "price", "amount",
                  "rounding", "financial", "billing", "ledger", "cents"],
        slots=[
            Slot("target", "Which variable names are monetary?",
                 example="price, amount, balance, total",
                 transform=_substring_alternation,
                 default="price, amount, balance, salary, total, cost, fee, payment, refund, subtotal"),
        ],
        extra_args={
            "value_type": "float",
            "exclude_target": "(?i).*(latency|duration|elapsed|runtime|timeout|seconds|_ms|_pct|percent|ratio|rate|score|distance|temperature|count|bytes|loss|grad|logit|norm|temp|scale|prob|threshold|epoch|weight|bias|dim|alpha|beta|gamma|entropy|variance|mean|std|lr|sleep|backoff|interval|delay|wait|retry|jitter|size|length|offset|index).*",
        },
        default_severity="BLOCK",
        default_message="Float used for a monetary value.",
        default_fix='from decimal import Decimal\nprice = Decimal("10.99")',
        make_tests=_tests_float_money,
    ),
    RuleTemplate(
        slug="no-pii-in-logs",
        title="Sensitive fields must never be logged",
        handler="arg_matches_identifier",
        phrases=[r"(log|logging|print).*(pii|password|secret|sensitive|personal)",
                 r"(pii|password|sensitive).*(log|logging|print)", r"never log"],
        keywords=["log", "logging", "pii", "password", "ssn", "sensitive",
                  "redact", "mask", "gdpr", "personal"],
        slots=[
            Slot("callee", "Which logging calls?",
                 example="logger.info, print",
                 transform=_callee_alternation,
                 default="logging.info, logging.debug, logging.warning, logging.error, logger.info, logger.debug, logger.warning, logger.error, print"),
            Slot("pattern", "Which field names are sensitive?",
                 example="password, ssn, credit_card",
                 transform=_substring_alternation,
                 default="password, passwd, ssn, credit_card, card_number, cvv, secret, api_key, access_token, passport"),
        ],
        include=["**/*.py", "**/*.js", "**/*.ts"],
        default_severity="BLOCK",
        default_message="Possible PII or credential passed into log output.",
        default_fix='logger.info("event", extra={"user_id": user.id})',
        make_tests=_tests_pii_in_logs,
    ),
    RuleTemplate(
        slug="no-hardcoded-secrets",
        title="Credentials must come from the environment, not source",
        handler="hardcoded_literal",
        phrases=[r"hardcod", r"in source control", r"commit.*(secret|key|password)",
                 r"environment variable"],
        keywords=["secret", "credential", "apikey", "token", "password", "hardcoded", "vault", "env"],
        slots=[
            Slot("target", "Which variable names hold credentials?",
                 example="api_key, secret, password, token",
                 transform=_substring_alternation,
                 default="api_key, apikey, secret, password, passwd, access_token, auth_token, api_token, bearer_token, refresh_token, secret_token, session_token, credential, private_key, access_key"),
        ],
        extra_args={"min_length": 8},
        include=["**/*.py", "**/*.js", "**/*.ts", "**/*.go", "**/*.java"],
        default_severity="BLOCK",
        default_message="Hardcoded secret assigned to a credential-named variable.",
        default_fix='import os\nAPI_KEY = os.environ["API_KEY"]',
        make_tests=_tests_hardcoded_literal,
    ),
    RuleTemplate(
        slug="no-sql-concat",
        title="SQL must be parameterised, never built by string",
        handler="sql_injection",
        phrases=[r"sql injection", r"parameteri", r"(concat|interpolat|f-string).*(sql|query)",
                 r"(sql|query).*(concat|interpolat)"],
        keywords=["sql", "injection", "query", "cursor", "execute", "parameterized", "orm"],
        slots=[
            Slot("callee", "Which execute methods?",
                 example=".execute", default=r".*\.(execute|executemany|raw)",
                 required=False),
        ],
        default_severity="BLOCK",
        default_message="SQL built by concatenation or interpolation — injection risk.",
        default_fix='cursor.execute("SELECT * FROM t WHERE id = %s", (uid,))',
        make_tests=_tests_sql,
    ),
    # --- Generic catch-alls. These carry most of a real CLAUDE.md. ---
    RuleTemplate(
        slug="forbid-call",
        title="A function must never be called",
        handler="call_forbidden",
        phrases=[r"never (use|call)", r"(do not|don't) (use|call)", r"avoid (using|calling)",
                 r"forbidden", r"banned", r"prohibited"],
        keywords=["never", "forbidden", "banned", "avoid", "eval", "exec", "deprecated"],
        slots=[
            Slot("callee", "Which function(s) must never be called?",
                 example="eval, exec", transform=_callee_alternation),
        ],
        default_severity="WARN",
        default_message="Forbidden function call.",
        make_tests=_tests_forbidden_call,
    ),
    RuleTemplate(
        slug="forbid-import",
        title="A module must never be imported",
        handler="import_forbidden",
        phrases=[r"never import", r"(do not|don't) import", r"stop (using|importing)",
                 r"migrate (away|off)", r"deprecated (library|module|package)"],
        keywords=["import", "module", "library", "package", "dependency", "deprecated", "pickle"],
        slots=[
            Slot("module", "Which module(s) must never be imported?",
                 example="pickle, dill", transform=_alternation),
        ],
        default_severity="WARN",
        default_message="Forbidden import.",
        make_tests=_tests_forbidden_import,
    ),
]

BY_SLUG = {t.slug: t for t in CATALOG}


def match_templates(text: str, limit: int = 3) -> list[tuple[RuleTemplate, int]]:
    """Rank templates against a sentence. Empty when nothing scores."""
    scored = [(t, t.score(text)) for t in CATALOG]
    scored = [(t, s) for t, s in scored if s > 0]
    scored.sort(key=lambda pair: (-pair[1], pair[0].slug))
    return scored[:limit]
