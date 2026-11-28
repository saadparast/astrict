"""
`astrict capture` — turn prose into tested rules.

The adoption problem this solves: Astrict's pitch assumes a team has written
its tribal knowledge down. Most have a thin CLAUDE.md of style preferences and
no post-mortems on file. For those teams a blank `.astrict/` is a tool plus
homework, and the homework is writing AST YAML by hand. Nobody does that.

So capture reads what they already have — a CLAUDE.md, a pasted incident
summary, a senior engineer's PR comment — proposes rules, and **verifies each
one before writing it**. The verification is the whole point. A generated rule
is only kept if it catches its own failing snippet and leaves its own passing
snippet alone. Anything else is discarded with a reason, because a rule that
can fail a build and has never been run is worse than no rule.

Three sources, same pipeline:

    astrict capture --from CLAUDE.md      # mine an existing rules file
    astrict capture --text "..."          # paste a post-mortem or PR comment
    astrict capture                       # interactive, from scratch

The default path uses no LLM at all: pattern matching against
`templates.CATALOG`. `--llm ollama` adds a local model for the sentences the
catalogue cannot place, and its output goes through exactly the same
verification, so a hallucinated rule cannot reach disk.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from .templates import BY_SLUG, RuleTemplate, match_templates

# A sentence is a candidate rule when it is normative. These are the words
# engineers actually use when they are laying down a law.
NORMATIVE = re.compile(
    r"\b(never|always|must|must not|mustn't|should|shouldn't|do not|don't|"
    r"avoid|forbidden|banned|prohibited|required|require|ensure|only use|"
    r"use .* instead|no longer|stop using|migrate off)\b",
    re.IGNORECASE,
)

# Lines that look like prose rules but are really headings, links or code.
SKIP_LINE = re.compile(r"^\s*(#{1,6}\s|```|\||!\[|<)")

INCIDENT_DATE = re.compile(r"\b(20\d{2}[-/]\d{1,2}[-/]\d{1,2})\b")
INCIDENT_ID = re.compile(r"\b(INC[-_]?\d+|[A-Z]{2,8}-\d{1,6})\b")
PR_LINK = re.compile(r"https?://\S*(?:/pull/|/merge_requests/)\d+")
COST = re.compile(r"[$€£]\s?\d[\d,.]*\s?[kKmM]?\b")
BACKTICKED = re.compile(r"`([^`\n]{1,80})`")


@dataclass
class Statement:
    """One normative sentence lifted out of prose."""

    text: str
    source: str = ""
    line: int = 0
    code_tokens: list[str] = field(default_factory=list)

    @property
    def slug(self) -> str:
        return slugify(self.text)


@dataclass
class Candidate:
    """A proposed rule, before provenance and verification."""

    statement: Statement
    template: RuleTemplate
    confidence: int
    args: dict = field(default_factory=dict)

    @property
    def rule_id(self) -> str:
        return f"{{layer}}.{self.template.slug}"


def slugify(text: str, max_words: int = 5) -> str:
    """`Never use eval() in handlers` -> `never-use-eval-in-handlers`"""
    text = re.sub(r"`([^`]*)`", r"\1", text)
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    stop = {
        "the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "we",
        "you", "our", "is", "are", "be", "it", "this", "that", "with", "at",
        "by", "from", "as", "all", "any", "please",
    }
    kept = [w for w in words if w not in stop][:max_words]
    return "-".join(kept) or "captured-rule"


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

def extract_statements(text: str, source: str = "") -> list[Statement]:
    """Pull normative statements out of markdown or plain prose.

    Markdown bullets are treated as whole statements, because that is how
    rules files are written. Paragraphs are split into sentences.
    """
    out: list[Statement] = []
    in_fence = False

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line.strip():
            continue
        if SKIP_LINE.match(line):
            continue

        bullet = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$", line)
        chunks = [bullet.group(1)] if bullet else re.split(r"(?<=[.!?])\s+", line.strip())

        for chunk in chunks:
            chunk = chunk.strip().strip("-*• ")
            # Strip markdown emphasis and checkbox syntax.
            chunk = re.sub(r"^\[[ xX]\]\s*", "", chunk)
            chunk = re.sub(r"\*\*([^*]*)\*\*", r"\1", chunk)
            # Sentence splitting can orphan one half of a `**bold**` pair.
            chunk = chunk.replace("**", "").strip()
            if len(chunk) < 12 or len(chunk) > 400:
                continue
            if not NORMATIVE.search(chunk):
                continue
            out.append(
                Statement(
                    text=chunk,
                    source=source,
                    line=lineno,
                    code_tokens=[m for m in BACKTICKED.findall(chunk)],
                )
            )

    # De-duplicate on normalised text.
    seen: set[str] = set()
    uniq: list[Statement] = []
    for s in out:
        key = re.sub(r"\W+", " ", s.text.lower()).strip()
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return uniq


def extract_provenance(text: str) -> dict:
    """Mine incident ids, dates, PR links and costs out of a post-mortem."""
    prov: dict = {}
    m = INCIDENT_ID.search(text)
    if m:
        prov["incident"] = m.group(1)
    d = INCIDENT_DATE.search(text)
    if d:
        prov.setdefault("incident", d.group(1))
        prov["incident_date"] = d.group(1).replace("/", "-")
    pr = PR_LINK.search(text)
    if pr:
        prov["decision_pr"] = pr.group(0)
    c = COST.search(text)
    if c:
        prov["cost"] = c.group(0).strip()
    return prov


# ---------------------------------------------------------------------------
# Proposing
# ---------------------------------------------------------------------------

def _seed_args(statement: Statement, template: RuleTemplate) -> dict:
    """Guess slot values from code tokens in the sentence.

    Two lessons from running this over real rules files:

    1. **Never seed a variable-name slot from backticks.** Prose backticks the
       thing you should *use*, not the thing being constrained: "all prices and
       amounts must use `Decimal`" yields `Decimal`, and seeding that into
       `target` produces a rule that watches variables named "decimal" and
       ignores `price`. Worse, the generated test cases inherit the same
       mistake, so the rule verifies cleanly while being semantically wrong —
       the one failure mode self-verification cannot catch on its own. Name
       slots therefore come from the template default or an explicit answer.

    2. **Assign the remaining tokens by shape.** "Always pass `region_name` to
       `boto3.client`" has one dotted token and one bare identifier; the dotted
       one is the callee and the bare one is the keyword argument. Sweeping both
       into `callee` produced a rule that matched neither.
    """
    args: dict = {}
    tokens = [t.strip().rstrip("()") for t in statement.code_tokens if t.strip()]
    tokens = [t for t in tokens if re.fullmatch(r"[A-Za-z_][\w.]*", t)]

    # Dotted or clearly namespaced tokens are calls; bare snake_case ones are
    # argument or module names.
    call_like = [t for t in tokens if "." in t]
    plain = [t for t in tokens if "." not in t]

    slot_names = {s.name for s in template.slots}

    for slot in template.slots:
        seeded: Optional[str] = None

        if slot.name == "callee":
            if call_like:
                seeded = ", ".join(call_like)
            elif plain and "kwarg" not in slot_names:
                # No kwarg slot to compete for the bare tokens, so they are the
                # callees: "do not use `eval` or `exec`".
                seeded = ", ".join(plain)
                plain = []
        elif slot.name == "module":
            seeded = ", ".join(plain) if plain else None
            plain = []
        elif slot.name == "kwarg":
            seeded = plain[0] if plain else None
            if seeded:
                plain = plain[1:]
        # "target" and any other name-pattern slot: deliberately not seeded.

        if seeded:
            args[slot.name] = slot.finalize(seeded)
        elif slot.default:
            args[slot.name] = slot.finalize(slot.default)

    args.update(template.extra_args)
    return args


def propose(statements: list[Statement], min_confidence: int = 2) -> list[Candidate]:
    """Match statements against the catalogue, best first."""
    out: list[Candidate] = []
    for st in statements:
        matches = match_templates(st.text, limit=1)
        if not matches:
            continue
        template, score = matches[0]
        if score < min_confidence:
            continue
        out.append(
            Candidate(
                statement=st,
                template=template,
                confidence=score,
                args=_seed_args(st, template),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Emitting YAML
# ---------------------------------------------------------------------------

def _yaml_block(value: str, indent: int) -> str:
    pad = " " * indent
    lines = [ln.rstrip() for ln in value.strip().splitlines()] or [""]
    return "|\n" + "\n".join(pad + ln for ln in lines)


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_rule(
    candidate: Candidate,
    *,
    layer: str,
    severity: str,
    author: str,
    rule_id: Optional[str] = None,
    incident: str = "",
    decision_pr: str = "",
    rationale: str = "",
    message: str = "",
    fix: str = "",
    created: Optional[str] = None,
) -> str:
    """Render one rule as YAML, with its generated test cases inline."""
    t = candidate.template
    rid = rule_id or f"{layer.lower()}.{candidate.statement.slug}"
    severity = severity.upper()
    message = (message or t.default_message or candidate.statement.text).strip()
    fix = (fix or t.default_fix).strip()
    # The sentence the human wrote IS the tribal knowledge. Keep it verbatim.
    rationale = (rationale or candidate.statement.text).strip()
    created = created or date.today().isoformat()

    fail, ok = t.tests_for(candidate.args)

    L: list[str] = []
    L.append("")
    L.append(f"  # Captured from {candidate.statement.source or 'input'}"
             + (f":{candidate.statement.line}" if candidate.statement.line else ""))
    L.append(f"  # Original wording: {candidate.statement.text[:160]}")
    L.append("  - metadata:")
    L.append(f"      id: {_yaml_str(rid)}")
    L.append('      version: "1.0.0"')
    L.append(f"      author: {_yaml_str(author)}")
    L.append(f'      created: "{created}"')
    if incident:
        L.append(f"      incident: {_yaml_str(incident)}")
    if decision_pr:
        L.append(f"      decision_pr: {_yaml_str(decision_pr)}")
    L.append(f"      rationale: {_yaml_block(rationale, 8)}")
    L.append(f'      tags: ["captured"]')
    L.append(f"      layer: {layer.upper()}")
    L.append(f"      severity: {severity}")
    L.append("      scope:")
    L.append("        include: [" + ", ".join(_yaml_str(p) for p in t.include) + "]")
    if t.languages:
        L.append("        languages: [" + ", ".join(_yaml_str(x) for x in t.languages) + "]")
    L.append("      pattern:")
    L.append("        type: ast")
    L.append(f"        handler: {t.handler}")
    if candidate.args:
        L.append("        args:")
        for key, value in candidate.args.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                L.append(f"          {key}: {value}")
            else:
                L.append(f"          {key}: {_yaml_str(str(value))}")
    L.append(f"      message: {_yaml_block(message, 8)}")
    if fix:
        L.append(f"      fix: {_yaml_block(fix, 8)}")
    if fail or ok:
        L.append("      test_cases:")
        if fail:
            L.append("        fail:")
            for snippet in fail:
                L.append("          - |")
                for ln in snippet.splitlines():
                    L.append("              " + ln)
        if ok:
            L.append("        pass:")
            for snippet in ok:
                L.append("          - |")
                for ln in snippet.splitlines():
                    L.append("              " + ln)
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# Verification — the part that makes this trustworthy
# ---------------------------------------------------------------------------

@dataclass
class Verification:
    ok: bool
    reason: str = ""
    missed: list[str] = field(default_factory=list)
    false_positives: list[str] = field(default_factory=list)
    checked: int = 0


def load_rules_from_yaml(yaml_text: str, source: str = "<captured>") -> list:
    """Parse a rules YAML fragment into Rule objects."""
    from .loader import RuleLoader

    try:
        from ruamel.yaml import YAML

        data = YAML(typ="safe").load(yaml_text)
    except ImportError:  # pragma: no cover
        import yaml as pyyaml

        data = pyyaml.safe_load(yaml_text)
    if not data:
        return []
    return RuleLoader()._parse_rules_data(data, source)


def verify_rule_yaml(yaml_text: str) -> Verification:
    """Run a captured rule against its own generated cases.

    A rule that misses its failing snippet does not work. A rule that fires on
    its passing snippet will produce false positives in real code. Either way
    it does not get written.
    """
    from .engine import Engine

    rules = load_rules_from_yaml("rules:\n" + yaml_text)
    if not rules:
        return Verification(False, "the generated YAML did not parse into a rule")
    rule = rules[0]

    cases = rule.test_cases or {}
    fail = cases.get("fail") or []
    ok = cases.get("pass") or []
    if not fail:
        return Verification(
            False,
            "no failing example could be generated, so the rule is unproven",
        )

    engine = Engine()
    language = (rule.scope.languages or ["python"])[0]
    missed: list[str] = []
    false_positives: list[str] = []

    for snippet in fail:
        if not engine.scan_snippet(snippet, [rule], language=language).violations:
            missed.append(snippet.strip())
    for snippet in ok:
        if engine.scan_snippet(snippet, [rule], language=language).violations:
            false_positives.append(snippet.strip())

    if missed or false_positives:
        bits = []
        if missed:
            bits.append(f"missed {len(missed)} violating example(s)")
        if false_positives:
            bits.append(f"fired on {len(false_positives)} compliant example(s)")
        return Verification(False, " and ".join(bits), missed, false_positives,
                            len(fail) + len(ok))
    return Verification(True, "", checked=len(fail) + len(ok))


# ---------------------------------------------------------------------------
# Writing into .astrict/
# ---------------------------------------------------------------------------

def target_file(project_root: Path, layer: str) -> Path:
    name = {"GLOBAL": "global.yaml", "TEAM": "team.yaml", "PERSONAL": "personal.yaml"}
    return project_root / ".astrict" / name.get(layer.upper(), "team.yaml")


def append_rule(path: Path, rule_yaml: str) -> None:
    """Append a rule, creating the file with a header if needed.

    Appending text rather than round-tripping through a YAML library keeps
    every comment and bit of formatting the team already wrote.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or not path.read_text().strip():
        header = (
            "# =============================================================================\n"
            "# ASTRICT RULES\n"
            "# Rules below were captured with `astrict capture` and verified against\n"
            "# their own test cases. Run `astrict test` after editing.\n"
            "# =============================================================================\n\n"
            "rules:\n"
        )
        path.write_text(header + rule_yaml)
        return

    existing = path.read_text().rstrip("\n")
    if not re.search(r"^rules:\s*$", existing, re.MULTILINE):
        existing += "\n\nrules:"
    path.write_text(existing + "\n" + rule_yaml)


def existing_rule_ids(project_root: Path) -> set[str]:
    """Rule ids already defined, so capture never emits a duplicate.

    Reads the directory directly rather than going through load_project, which
    logs a warning when .astrict/ is absent — and during capture its absence is
    the normal case, not a problem worth telling the user about.
    """
    from .loader import RuleLoader

    directory = project_root / ".astrict"
    if not directory.is_dir():
        return set()
    return {r.id for r in RuleLoader().load_directory(directory)}


# ---------------------------------------------------------------------------
# Optional local LLM path
# ---------------------------------------------------------------------------

LLM_PROMPT = """You convert one engineering rule written in prose into an Astrict rule.

Reply with ONLY a JSON object, no prose, no code fence:
{{"handler": "<handler>", "args": {{...}}, "message": "<one line>", "fix": "<corrected code>"}}

Available handlers and their args:
- call_missing_kwarg: {{"callee": "<regex of fully-qualified call>", "kwarg": "<name>"}}
- call_forbidden: {{"callee": "<regex>"}}
- import_forbidden: {{"module": "<regex>"}}
- assignment_type: {{"target": "<regex of variable names>", "value_type": "float"}}
- arg_matches_identifier: {{"callee": "<regex>", "pattern": "<regex of field names>"}}
- hardcoded_literal: {{"target": "<regex of variable names>", "min_length": 8}}
- sql_injection: {{"callee": "<regex>"}}

Regexes are fully anchored against the identifier, so write `requests\\.(get|post)`,
not `.*requests.*`. For variable-name matching use `(?i).*(name1|name2).*`.
If no handler fits, reply {{"handler": null}}.

The rule: {statement}
"""


def llm_propose(statement: Statement, model: str = "qwen2.5-coder", timeout: int = 60) -> Optional[Candidate]:
    """Ask a local Ollama model to place a sentence the catalogue could not.

    The result still goes through `verify_rule_yaml`, so a confidently wrong
    answer is rejected the same as a badly matched template.
    """
    prompt = LLM_PROMPT.format(statement=statement.text)
    try:
        proc = subprocess.run(
            ["ollama", "run", model],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None

    raw = proc.stdout.strip()
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None

    handler = data.get("handler")
    if not handler:
        return None

    template = next((t for t in BY_SLUG.values() if t.handler == handler), None)
    if template is None:
        return None

    args = data.get("args") or {}
    if not isinstance(args, dict):
        return None

    cand = Candidate(statement=statement, template=template, confidence=1, args=dict(args))
    if data.get("message"):
        template = template  # message applied by caller via render_rule
    return cand
