"""
Astrict AST rule handlers.

These replace the regex "ai_pattern" defaults with genuine structural checks.
Each handler is a pure function:

    handler(parsed, args) -> list[Match]

and must obey three rules, because a static analysis tool dies of false
positives long before it dies of missed detections:

1. If the file does not parse cleanly, the caller skips structural handlers.
   Agents save half-written files constantly.
2. When the handler cannot prove a violation, it stays silent. Unknown
   argument unpacking (``**kwargs``), dynamic callees and unresolved symbols
   all mean "no finding", never "probably a finding".
3. String *contents* are never scanned for identifier-ish words. The old
   regex rules flagged ``logger.info("password reset email sent")`` as PII.
   Handlers look at identifiers and attributes only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Optional

from .parser import ParsedFile


@dataclass
class Match:
    """A structural match, before it becomes a Violation."""

    line: int
    column: int
    end_line: int
    end_column: int
    text: str
    note: str = ""


@lru_cache(maxsize=256)
def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def _full_match(pattern: str, value: str) -> bool:
    """Anchored match. Rule authors write `requests.get`, not `.*requests.*`."""
    return bool(_rx(pattern).fullmatch(value))


def _search(pattern: str, value: str) -> bool:
    return bool(_rx(pattern).search(value))


def _target_matches(args: dict[str, Any], name: str) -> bool:
    """Match an identifier against `target`, honouring `exclude_target`.

    Name-based heuristics are unavoidable for rules like "is this variable
    money?", and they are *always* ambiguous at the edges: `order_total` is
    money, `latency_total` is milliseconds. Rather than pretend otherwise,
    rules get an explicit exclusion list, so a team can tune the rule instead
    of deleting it the first time it cries wolf.
    """
    include = args.get("target", "")
    if not include or not _search(include, name):
        return False
    exclude = args.get("exclude_target", "")
    if exclude and _search(exclude, name):
        return False
    return True


def _mk(parsed: ParsedFile, node, note: str = "") -> Match:
    return Match(
        line=node.start_point[0] + 1,
        column=node.start_point[1] + 1,
        end_line=node.end_point[0] + 1,
        end_column=node.end_point[1] + 1,
        text=parsed.node_text(node).strip()[:200],
        note=note,
    )


# ---------------------------------------------------------------------------
# Language-specific node vocabulary
# ---------------------------------------------------------------------------

CALL_NODES = {
    "python": "call",
    "javascript": "call_expression",
    "typescript": "call_expression",
    "go": "call_expression",
    "java": "method_invocation",
    "rust": "call_expression",
}

ARGS_FIELD = {
    "python": "arguments",
    "javascript": "arguments",
    "typescript": "arguments",
    "go": "arguments",
    "java": "arguments",
    "rust": "arguments",
}

FUNC_FIELD = {
    "python": "function",
    "javascript": "function",
    "typescript": "function",
    "go": "function",
    "java": "name",
    "rust": "function",
}

FLOAT_LITERALS = {"float", "number"}


def _callee_text(parsed: ParsedFile, call_node) -> Optional[str]:
    field = FUNC_FIELD.get(parsed.language)
    if not field:
        return None
    fn = call_node.child_by_field_name(field)
    if fn is None:
        return None
    text = parsed.node_text(fn)
    # Normalise whitespace/newlines inside chained callees.
    return re.sub(r"\s+", "", text)


def _arg_list(parsed: ParsedFile, call_node):
    field = ARGS_FIELD.get(parsed.language)
    if not field:
        return None
    return call_node.child_by_field_name(field)


def _iter_calls(parsed: ParsedFile):
    call_type = CALL_NODES.get(parsed.language)
    if not call_type:
        return
    for node in parsed.walk():
        if node.type == call_type:
            yield node


# ---------------------------------------------------------------------------
# Handler: call_missing_kwarg
# ---------------------------------------------------------------------------

def call_missing_kwarg(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag calls to `callee` that do not pass keyword argument `kwarg`.

        handler: call_missing_kwarg
        args:
          callee: "requests\\.(get|post|put|patch|delete|head|request)"
          kwarg: "timeout"

    This is the rule the 2.0.0 README tried to express as
    ``requests\\.(get|post)\\([^)]*(?!timeout)[^)]*\\)``, which matched every
    call including compliant ones. Structurally it is unambiguous.

    Stays silent when the call unpacks unknown kwargs (``**opts``), because
    the timeout may well be in there.
    """
    callee_pat = args.get("callee", "")
    kwarg = args.get("kwarg", "")
    if not callee_pat or not kwarg:
        return []

    out: list[Match] = []
    for call in _iter_calls(parsed):
        callee = _callee_text(parsed, call)
        if callee is None or not _full_match(callee_pat, callee):
            continue

        arglist = _arg_list(parsed, call)
        if arglist is None:
            continue

        found = False
        unknown = False
        for child in arglist.named_children:
            if child.type == "keyword_argument":
                name = child.child_by_field_name("name")
                if name is not None and parsed.node_text(name) == kwarg:
                    found = True
                    break
            elif child.type == "dictionary_splat":
                unknown = True  # **opts could carry it
            elif child.type in ("spread_element", "object"):
                unknown = True  # JS: f(url, {...opts})

        if not found and not unknown:
            out.append(_mk(parsed, call, f"missing `{kwarg}=`"))
    return out


# ---------------------------------------------------------------------------
# Handler: assignment_type  (float-for-money, with symbol tracking)
# ---------------------------------------------------------------------------

_SAFE_MONEY_CALLS = re.compile(r"(^|\.)(Decimal|Money|to_decimal|from_decimal)$")


def _is_float_literal(parsed: ParsedFile, node) -> bool:
    if node is None:
        return False
    if node.type in FLOAT_LITERALS:
        return "." in parsed.node_text(node) or "e" in parsed.node_text(node).lower()
    return False


def _float_origin(parsed: ParsedFile, node, floats: set[str], depth: int = 0) -> Optional[str]:
    """Return a human reason if `node` evaluates to a float, else None.

    Deliberately shallow. It resolves literals, float() casts, arithmetic on a
    float, and names already known to hold a float inside the same function.
    Anything else is unknown and therefore clean.
    """
    if node is None or depth > 6:
        return None

    t = node.type

    if _is_float_literal(parsed, node):
        return "float literal"

    if t in ("identifier",):
        name = parsed.node_text(node)
        if name in floats:
            return f"`{name}` holds a float"
        return None

    if t == "call":
        callee = _callee_text(parsed, node) or ""
        if callee == "float":
            return "float() cast"
        if _SAFE_MONEY_CALLS.search(callee):
            return None
        return None

    if t in ("binary_operator", "binary_expression"):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        op = None
        for c in node.children:
            if not c.is_named:
                op = parsed.node_text(c)
        # Division always produces a float in Python 3 for ints too.
        if op == "/" and parsed.language == "python":
            return "true division produces float"
        for side in (left, right):
            reason = _float_origin(parsed, side, floats, depth + 1)
            if reason:
                return f"arithmetic on {reason}"
        return None

    if t in ("parenthesized_expression", "unary_operator"):
        for c in node.named_children:
            reason = _float_origin(parsed, c, floats, depth + 1)
            if reason:
                return reason
        return None

    if t == "augmented_assignment":
        return None

    return None


def _collect_float_symbols(parsed: ParsedFile, scope) -> set[str]:
    """Names assigned a float within `scope` (a function node or the root)."""
    floats: set[str] = set()
    # Two passes so `x = 1.5` before `price = x` resolves regardless of order.
    for _ in range(2):
        for node in _iter_scope(scope):
            if node.type == "assignment":
                target = node.child_by_field_name("left")
                value = node.child_by_field_name("right")
                if target is None or target.type != "identifier":
                    continue
                if _float_origin(parsed, value, floats):
                    floats.add(parsed.node_text(target))
            elif node.type == "typed_parameter":
                ann = node.child_by_field_name("type")
                if ann is not None and parsed.node_text(ann).strip() == "float":
                    for c in node.named_children:
                        if c.type == "identifier":
                            floats.add(parsed.node_text(c))
    return floats


def _iter_scope(scope):
    """Yield nodes under a scope node, without descending into nested functions."""
    stack = [scope]
    nested = {"function_definition", "function_declaration", "method_definition"}
    first = True
    while stack:
        node = stack.pop()
        if not first and node.type in nested:
            continue
        first = False
        yield node
        stack.extend(reversed(node.named_children))


def assignment_type(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag assignments to names matching `target` whose value is of `value_type`.

        handler: assignment_type
        args:
          target: "(?i).*(price|amount|balance|salary|total|cost|fee|payment).*"
          value_type: float

    Catches the indirect cases the regex version missed entirely:
        x = 10.5; price = x
        total = qty * 1.5
        price = float(raw)
        def charge(price: float)
    and does not fire on ``price = Decimal("10.99")``.
    """
    target_pat = args.get("target", "")
    value_type = args.get("value_type", "float")
    if not target_pat or value_type != "float":
        return []
    if parsed.language != "python":
        return []

    out: list[Match] = []
    seen: set[tuple[int, int]] = set()

    scopes = [parsed.root_node] + parsed.find_nodes("function_definition")
    for scope in scopes:
        floats = _collect_float_symbols(parsed, scope)

        for node in _iter_scope(scope):
            target = value = None
            if node.type == "assignment":
                target = node.child_by_field_name("left")
                value = node.child_by_field_name("right")
            elif node.type == "augmented_assignment":
                target = node.child_by_field_name("left")
                value = node.child_by_field_name("right")
            elif node.type == "typed_parameter":
                ann = node.child_by_field_name("type")
                if ann is not None and parsed.node_text(ann).strip() == "float":
                    ident = next(
                        (c for c in node.named_children if c.type == "identifier"), None
                    )
                    if ident is not None and _target_matches(args, parsed.node_text(ident)):
                        key = (node.start_point[0], node.start_point[1])
                        if key not in seen:
                            seen.add(key)
                            out.append(_mk(parsed, node, "parameter annotated `float`"))
                continue
            else:
                continue

            if target is None or target.type != "identifier":
                continue
            name = parsed.node_text(target)
            if not _target_matches(args, name):
                continue

            reason = _float_origin(parsed, value, floats)
            if reason:
                key = (node.start_point[0], node.start_point[1])
                if key not in seen:
                    seen.add(key)
                    out.append(_mk(parsed, node, reason))
    return out


# ---------------------------------------------------------------------------
# Handler: arg_matches_identifier  (PII in logs, done properly)
# ---------------------------------------------------------------------------

def arg_matches_identifier(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag calls to `callee` where an *identifier* argument matches `pattern`.

        handler: arg_matches_identifier
        args:
          callee: "(logger|logging|log)\\.(debug|info|warning|error|critical)|print|console\\.(log|info|warn|error)"
          pattern: "(?i).*(password|passwd|ssn|credit_?card|card_number|cvv|secret|token|api_?key|dob|passport).*"

    Only identifiers, attribute bases and f-string interpolations are
    inspected. A literal string that merely mentions the word is not a leak,
    which is the dominant false positive in the regex version.
    """
    callee_pat = args.get("callee", "")
    pattern = args.get("pattern", "")
    if not callee_pat or not pattern:
        return []

    out: list[Match] = []
    for call in _iter_calls(parsed):
        callee = _callee_text(parsed, call)
        if callee is None or not _full_match(callee_pat, callee):
            continue
        arglist = _arg_list(parsed, call)
        if arglist is None:
            continue

        hit = None
        for node in _walk(arglist):
            if node.type in ("identifier", "property_identifier", "field_identifier"):
                # Skip the keyword name side of `key=value`.
                parent = node.parent
                if parent is not None and parent.type == "keyword_argument":
                    if parent.child_by_field_name("name") is node:
                        continue
                if _search(pattern, parsed.node_text(node)):
                    hit = node
                    break
        if hit is not None:
            out.append(
                _mk(parsed, call, f"`{parsed.node_text(hit)}` passed to {callee}")
            )
    return out


def _walk(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.named_children))


# ---------------------------------------------------------------------------
# Handler: hardcoded_literal  (secrets, done properly)
# ---------------------------------------------------------------------------

_PLACEHOLDER = re.compile(
    r"^(|x{3,}|\*{3,}|\.{3,}|changeme|placeholder|your[-_ ]?\w*|example\w*|dummy\w*|"
    r"test\w*|fake\w*|sample\w*|mock\w*|foo\w*|bar\w*|redacted|none|null|todo|"
    r"<[^>]*>|\$\{[^}]*\}|%s|\{\})$",
    re.IGNORECASE,
)

# Credential prefixes the vendors themselves publish as non-production. Stripe
# documents `sk_test_` / `pk_test_`; AWS uses AKIAIOSFODNN7EXAMPLE throughout
# its own docs. Flagging these trains people to ignore the rule.
_LOW_ENTROPY_WORD = re.compile(r"^[a-z][a-z_.\-]*$")

_TEST_CREDENTIAL = re.compile(
    r"^(sk_test_|pk_test_|rk_test_|whsec_test_|AKIAIOSFODNN7EXAMPLE|"
    r"xoxb-test|ghp_test|test[-_])",
    re.IGNORECASE,
)


def hardcoded_literal(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag assignments of a *string literal* to a name matching `target`.

        handler: hardcoded_literal
        args:
          target: "(?i).*(api_?key|secret|password|passwd|token|credential|private_?key).*"
          min_length: 8

    Does not fire on env lookups, function calls, empty strings or obvious
    placeholders — the things that made the regex version unusable in test
    fixtures and config templates.
    """
    target_pat = args.get("target", "")
    min_length = int(args.get("min_length", 8))
    if not target_pat:
        return []

    string_types = {"string", "string_literal", "template_string", "interpreted_string_literal"}
    out: list[Match] = []

    for node in parsed.walk():
        if node.type not in ("assignment", "variable_declarator", "pair"):
            continue
        target = node.child_by_field_name("left") or node.child_by_field_name("name") or node.child_by_field_name("key")
        value = node.child_by_field_name("right") or node.child_by_field_name("value")
        if target is None or value is None:
            continue
        name = parsed.node_text(target).strip().strip("'\"")
        if not _target_matches(args, name):
            continue
        if value.type not in string_types:
            continue  # env var, call, constant — not a hardcoded secret

        raw = parsed.node_text(value)
        inner = raw.strip()
        # Strip string prefixes (b"", r"", f"", u"", rb"") before the quotes.
        # Without this, celery's `KEYPASSWORD = b"samplepassword"` kept its
        # `b` and never matched the placeholder list.
        inner = re.sub(r'^[A-Za-z]{1,2}(?=["\'`])', "", inner)
        for q in ('"""', "'''", '"', "'", "`"):
            if inner.startswith(q) and inner.endswith(q) and len(inner) >= 2 * len(q):
                inner = inner[len(q) : -len(q)]
                break
        if len(inner) < min_length or _PLACEHOLDER.match(inner.strip()):
            continue
        # A constant whose value is its own name is a sentinel, not a secret.
        # Found in stripe-python:
        #     API_KEY_SERIALIZATION_CONSTANT = "API_KEY_SERIALIZATION_CONSTANT"
        if inner.strip().lower() == name.strip().lower():
            continue
        # Known test-credential prefixes published by the vendors themselves.
        if _TEST_CREDENTIAL.match(inner.strip()):
            continue
        # An all-lowercase word with no digits is a sentinel or an identifier,
        # not a credential. sqlalchemy produced three of these:
        #     _DEFAULT_TOKEN = "_sa_default"
        #     _UNICODE_TOKEN = "dbapiunicode"
        #     _RELATIONSHIP_TOKEN = "relationship"
        # A real secret carries entropy — digits, mixed case or symbols. A
        # weak all-lowercase password in source is almost always a fixture,
        # and missing one costs far less than crying wolf on every parser
        # token in the codebase.
        if _LOW_ENTROPY_WORD.match(inner.strip()):
            continue
        # An interpolated template is not a literal secret.
        if any(c.type in ("interpolation", "template_substitution") for c in value.named_children):
            continue
        out.append(_mk(parsed, node, f"`{name}` assigned a literal string"))
    return out


# ---------------------------------------------------------------------------
# Handler: sql_injection
# ---------------------------------------------------------------------------

_SQL_WORDS = re.compile(r"\b(select|insert|update|delete|drop|where|from)\b", re.IGNORECASE)


def sql_injection(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag SQL built by concatenation or interpolation inside an execute call.

        handler: sql_injection
        args:
          callee: ".*\\.execute|.*\\.executemany|.*\\.raw"

    Parameterised calls (``execute("... %s", (x,))``) are clean because the
    SQL argument is a plain literal.
    """
    callee_pat = args.get("callee", r".*\.(execute|executemany|raw)")
    out: list[Match] = []

    for call in _iter_calls(parsed):
        callee = _callee_text(parsed, call)
        if callee is None or not _full_match(callee_pat, callee):
            continue
        arglist = _arg_list(parsed, call)
        if arglist is None:
            continue
        first = next((c for c in arglist.named_children), None)
        if first is None:
            continue

        text = parsed.node_text(first)
        if not _SQL_WORDS.search(text):
            continue

        reason = None
        if first.type in ("binary_operator", "binary_expression"):
            reason = "SQL built with string concatenation"
        elif first.type in ("string", "template_string"):
            if any(
                c.type in ("interpolation", "template_substitution")
                for c in _walk(first)
            ):
                reason = "SQL built with string interpolation"
        elif first.type == "call":
            inner = _callee_text(parsed, first) or ""
            if inner.endswith(".format") or inner.endswith("%"):
                reason = "SQL built with .format()"

        if reason:
            out.append(_mk(parsed, call, reason))
    return out


# ---------------------------------------------------------------------------
# Handler: import_forbidden
# ---------------------------------------------------------------------------

def import_forbidden(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag imports of modules matching `module`.

        handler: import_forbidden
        args:
          module: "(pickle|cPickle)"
    """
    module_pat = args.get("module", "")
    if not module_pat:
        return []
    import_types = {
        "import_statement",
        "import_from_statement",
        "import_declaration",
        "use_declaration",
    }
    out: list[Match] = []
    for node in parsed.walk():
        if node.type not in import_types:
            continue
        for child in _walk(node):
            if child.type in ("dotted_name", "identifier", "string_fragment"):
                name = parsed.node_text(child).split(".")[0]
                if _full_match(module_pat, name):
                    out.append(_mk(parsed, node, f"imports `{name}`"))
                    break
    return out


# ---------------------------------------------------------------------------
# Handler: call_forbidden
# ---------------------------------------------------------------------------

def call_forbidden(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Flag any call to `callee`, unless it carries an exempting keyword.

        handler: call_forbidden
        args:
          callee: "hashlib\\.(md5|sha1)"
          unless_kwarg: "usedforsecurity"
          unless_kwarg_value: "False"

    Structural, so ``# eval() is dangerous`` in a comment and the string
    ``"eval"`` are both ignored — unlike the 2.0.0 `simple` matcher, which
    substring-matched node text and flagged `my_evaluator()` too.

    ``unless_kwarg`` exists because of a real false positive found by running
    this against `requests`: its HTTP Digest auth calls
    ``hashlib.md5(x, usedforsecurity=False)``, which is both mandated by
    RFC 2617 and explicitly marked by the caller as not security-relevant.
    Flagging a developer who has already said "I know, and it isn't for
    security" is exactly the kind of finding that gets a rule switched off, so
    the language's own exemption marker is honoured.
    """
    callee_pat = args.get("callee", "")
    if not callee_pat:
        return []
    unless = args.get("unless_kwarg", "")
    unless_value = str(args.get("unless_kwarg_value", "")).strip()

    out: list[Match] = []
    for call in _iter_calls(parsed):
        callee = _callee_text(parsed, call)
        if callee is None or not _full_match(callee_pat, callee):
            continue

        if unless:
            arglist = _arg_list(parsed, call)
            exempt = False
            if arglist is not None:
                for child in arglist.named_children:
                    if child.type != "keyword_argument":
                        continue
                    name = child.child_by_field_name("name")
                    if name is None or parsed.node_text(name) != unless:
                        continue
                    if not unless_value:
                        exempt = True
                        break
                    value = child.child_by_field_name("value")
                    if value is not None and parsed.node_text(value).strip() == unless_value:
                        exempt = True
                        break
            if exempt:
                continue

        out.append(_mk(parsed, call, f"calls `{callee}`"))
    return out


# ---------------------------------------------------------------------------
# Handler: query  (raw tree-sitter S-expression, escape hatch)
# ---------------------------------------------------------------------------

def tree_sitter_query(parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    """Run a raw tree-sitter query; report the `@violation` capture.

        handler: query
        args:
          query: "(call function: (identifier) @violation (#eq? @violation \"eval\"))"
    """
    query = args.get("query", "")
    capture = args.get("capture", "violation")
    if not query:
        return []
    caps = parsed.captures(query)
    nodes = caps.get(capture) or []
    if not nodes:
        for name, found in caps.items():
            nodes.extend(found)
    return [_mk(parsed, n, f"matched @{capture}") for n in nodes]


HANDLERS: dict[str, Callable[[ParsedFile, dict[str, Any]], list[Match]]] = {
    "call_missing_kwarg": call_missing_kwarg,
    "assignment_type": assignment_type,
    "arg_matches_identifier": arg_matches_identifier,
    "hardcoded_literal": hardcoded_literal,
    "sql_injection": sql_injection,
    "import_forbidden": import_forbidden,
    "call_forbidden": call_forbidden,
    "query": tree_sitter_query,
}


def run_handler(name: str, parsed: ParsedFile, args: dict[str, Any]) -> list[Match]:
    handler = HANDLERS.get(name)
    if handler is None:
        raise KeyError(f"Unknown AST handler {name!r}. Known: {', '.join(sorted(HANDLERS))}")
    return handler(parsed, args)
