# Astrict — launch and first-customer plan

Written 28 Nov 2026. Everything here assumes one part-time builder, not a team.
That constraint drives most of the sequencing: the plan optimises for *evidence
per hour spent*, not for surface area.

---

## 1. What the market actually looks like right now

Three facts worth having straight, because they decide what you can and cannot sell.

**The pain is documented in the vendors' own words.** Anthropic's Claude Code
documentation describes `CLAUDE.md`, `AGENTS.md` and `.claude/rules/` as
*"context, not enforced configuration."* Cursor describes its rules files as
*"included at the start of the model context."* You are not asserting that these
files get ignored — the vendors are telling you they are advisory. That sentence
is your entire positioning and it costs you nothing to defend.

**The demand is already written down as a feature request.** Claude Code issue
**#18660** asks for *"priority/enforcement syntax — a way to mark rules as
mandatory vs. advisory."* That is Astrict's GLOBAL/TEAM/PERSONAL hierarchy,
requested by a stranger, unprompted. There is a cluster of dev.to posts and
GitHub threads converging on the same conclusion — "CLAUDE.md is a suggestion,
hooks are laws" — and at least one person selling a $27 PDF of hook templates.
People are paying for worse solutions to this exact problem today.

**The generic-AppSec lane is closed.** Semgrep Guardian is $10/seat/month after
a 30-day trial, runs inside Claude Code, Cursor and Windsurf, and catches
malicious packages, hardcoded secrets and OWASP patterns at write time. Endor
Labs ships a free daemon; Snyk is building MCP security agents. Do not compete
there. You will lose on rule quality, and you should say so in your own README —
it buys credibility for the claim you *can* defend.

**What nobody occupies:** enforcement of rules a vendor cannot write for you.
Your architecture decisions. Your post-mortems. Your business invariants. Plus
two structural advantages Guardian cannot match without changing its product:
Guardian reports findings to the Semgrep cloud platform, and Astrict never sends
anything anywhere; and Guardian costs $10/seat where Astrict's enforcement layer
is Apache-2.0.

**One-line pitch:** *Semgrep secures the code your agent writes. Astrict makes it
follow your team's rules.*

That framing is co-existence, not competition. It is also an easier sell: nobody
has to rip anything out.

---

## 2. Two pushbacks on the strategy docs

### Pushback 1 — do not price the control plane per seat

Both docs propose $15–25/seat/month for the governance layer. That competes
head-on with a $10/seat incumbent that has more security coverage, a real
security brand, and a sales team. A buyer comparing line items sees a more
expensive product from an unknown solo maintainer.

Price on a different axis instead:

- **Per repository, or a flat team tier.** $199/month for up to 20 repos,
  $499/month unlimited. Policy distribution and audit logs are repo-shaped
  problems, not seat-shaped ones, and flat pricing removes the per-head
  comparison entirely.
- **Sell to the compliance budget, not the developer-tools budget.** "Evidence
  that your GDPR technical controls are enforced at write time, with an audit
  trail of every exception and who owns it" is a very different purchase from
  "$20 per developer for a linter." Compliance budgets are less price-sensitive
  and the buyer is a different person.

### Pushback 2 — `astrict capture` is not priority #2, it is the adoption gate

Both docs rank the prose-to-rule compiler second. It should be joint-first with
hooks, for a reason neither doc names: **most 5–40 person teams have not written
their tribal knowledge down.** Astrict's pitch assumes a `CLAUDE.md` full of
hard-won rules and three post-mortems on file. The median startup has a thin
`CLAUDE.md` of style preferences and no post-mortems at all.

For those teams, Astrict as shipped is an empty tool plus homework. `astrict
capture` — point it at whatever `CLAUDE.md` they do have, or paste a Slack
message from the incident channel, get a tested rule back — is what converts
"interesting" into "installed." Without it the starter packs are the entire
product, and starter packs are a commodity.

Build the interactive wizard first (zero LLM, works offline, no key required).
Add the Ollama/cloud path after.

---

## 3. Sequence

Gates, not dates. Do not start a phase until the previous gate is met; a
part-time schedule slips and the ordering is what protects you.

### Phase 0 — stop the bleeding (this week, ~4 hours)

The single highest-value hours in this whole document.

- [ ] **Yank 2.0.0 on PyPI.** Anyone following your own quick start gets a
      `ModuleNotFoundError`. Every hour it stays up burns a first impression you
      cannot get back.
- [ ] **Publish 2.1.0** from the fixed tree. The release workflow refuses to
      publish an artifact it has not installed and run.
- [ ] **Make the GitHub repo public**, or fix the PyPI project links. Right now
      Homepage, Repository, Issues and Changelog all dead-end, and the
      pre-commit snippet cannot resolve.
- [ ] **Fix the `docs.astrict.dev` link** in `pyproject.toml`. It points at a
      different product. Already removed in the current tree — just confirm the
      live PyPI metadata matches when you publish 2.1.0.
- [ ] **Register a domain you control** (`astrict.sh`, `astrict.tools`,
      `getastrict.com`). The other project holds `astrict.dev`, but you have
      priority: your PyPI release is 10 Feb 2026 against their npm package's
      10 Nov 2026, and they are still at v0.1.3. Do not rebrand. Keep
      `pip install astrict` as the canonical install line everywhere, since
      that name is unambiguously yours.

**Gate:** `pip install astrict && astrict init && astrict scan` works for a
stranger on a clean machine.

### Phase 1 — make it real for one team (1–2 weeks)

- [x] **`astrict capture` — built.** Mines `CLAUDE.md`, post-mortems and PR
      comments into rules, verifies each one against generated pass/fail
      snippets before writing, and mines incident ids, dates and PR links out of
      the prose. No LLM required; `--llm ollama` is optional and its output goes
      through the same verification.
- [ ] `--pack fintech`, `--pack reliability`, `--pack security` as `init` flags,
      10–15 tested rules each, every rule with false-positive traps in `pass`.
- [ ] **Ship as a Claude Code plugin, not just a pip package.** Guardian
      distributes through the Claude Marketplace — "Download in Claude
      Marketplace" is on Semgrep's own landing page. That is a discovery surface
      with intent-matched traffic and no CAC. A plugin that installs the hooks
      and MCP server in one click is strictly better distribution than
      `pip install`, and almost nobody is there yet.
- [ ] Record the 30-second GIF. Not a terminal demo — Claude Code editing a
      payment file, the hook firing with "🔥 caused the 2026-03-15 outage," the
      agent rewriting itself with `Decimal` unprompted. That GIF is the product.
      Top of the README, top of every post.

**Gate:** you have run Astrict on somebody else's repository and it found a real
violation they agreed was real.

### Phase 2 — ten design partners (2–3 weeks)

Not launch. Ten teams, by hand, no announcement.

Where they are: the GitHub threads above (#18660 and the CLAUDE.md-ignored
cluster), the dev.to comment sections, r/ClaudeAI and r/cursor, and anyone
posting about AI-generated PR slop. These are people who have *already*
articulated the problem in public. You are not educating a market; you are
answering people who asked.

The offer — and this is the important part — **is a service, not a signup:**

> "Send me your CLAUDE.md and your last three incidents. I'll convert them into
> enforced rules and get on a call to walk you through it. Free, 30 minutes, and
> you keep the rules whether or not you keep the tool."

Do ten of those. Three things come out of each one: a tested rule pack you own,
a reference user, and a list of objections that tells you what to build. The
rules you write for them become the starter packs.

Timezone note: Mumbai to US Pacific is awkward. Run these as async
written-report-plus-Loom for US teams and live calls for EU/UK, where your
morning is their morning.

**Gate:** three teams still have Astrict installed two weeks after the call,
with no nudging from you. If zero do, the product is wrong and launching will
only tell you that louder.

### Phase 3 — launch (1 week)

Only after Phase 2's gate. You get one Show HN.

- **Lead artifact: the "Famous Production Outages as Enforced Rules" repo.** Ten
  well-known public post-mortems — Knight Capital, the Cloudflare regex, the
  classic missing-timeout cascades, float rounding in billing — each as a
  working Astrict rule with the real incident linked and tests that pass.
  Clonable and runnable in 30 seconds. This is the best idea in your strategy
  docs. It is shareable on its own merits, it is educational rather than
  promotional, and it demonstrates the entire product thesis without a single
  claim about your tool.
- **Show HN title:** *"Show HN: Astrict – your CLAUDE.md is advice; this makes it
  enforced"*. Open the post with Anthropic's own "context, not enforced
  configuration" line. Be explicit that Semgrep Guardian is better at security
  and that Astrict does a different job — HN rewards that and punishes the
  opposite.
- Cross-post to r/ClaudeAI, r/cursor, r/Python, and the dev.to threads where
  people already concluded hooks are the answer. Comment, don't drop links.
- Be at your desk for 6 hours after posting. Answer everything.

**Disclose the pipe-mode gap yourself.** Hooks do not fire in `claude -p` or bare
mode, so fully autonomous runs get no hook protection. Someone on HN will find
this. Finding it in your own README is a credibility gain; being caught is a
credibility loss. The answer is good: hooks are a fast feedback loop, `astrict
scan --diff` in CI is the boundary.

**Gate:** 200 GitHub stars and 50 installs is a good launch. 20 stars means the
positioning is wrong, not that you need more features.

### Phase 4 — revenue (month 2+)

Keep free forever: CLI, engine, all packs, VS Code extension, MCP server, hooks,
SARIF. That is the whole enforcement layer and it should never cost anything.

Charge for what only matters once a company has many repos:

1. **Locked central policy distribution** — one GLOBAL policy synced to every
   repo and laptop, signed, where a developer or agent cannot edit it locally.
2. **Exception approval workflow** — a bypass request opens a PR or Slack
   approval; the audit log records who waived what, why, and when it expires.
3. **Multi-repo compliance reporting** — which rules are waived where, which
   modules keep reproducing past outage patterns, which agent sessions trigger
   the most violations.
4. **Regulated rule packs** — GDPR technical controls, SOC 2, PCI-DSS, HIPAA.

Flat team tiers, per the pushback above.

**On the GDPR pack:** build it, but be scrupulous about the claim. Static
analysis cannot prove GDPR compliance — that needs contracts, DPAs and
organisational process. What it can do is enforce *code-level technical controls
mapped to specific articles*, which is genuinely valuable and genuinely
checkable. Your strategy doc already says this; keep that honesty in the
marketing, because the buyer is a compliance person who will immediately know if
you have overclaimed, and overclaiming to that buyer is unrecoverable.

The local-only architecture is your strongest card with EU and fintech teams:
Guardian reports to a US cloud platform, and Astrict's source never leaves the
machine. For a GDPR-anxious buyer that is not a feature, it is the precondition.

---

## 4. "Getting clients" — two different things

### (a) First paying customers for Astrict

Do not sell until Phase 2's gate is met. The conversion motion is: design
partner → still installed after two weeks → "I'm building central policy
distribution and an audit log for exceptions; would your team pay $199/month for
that?" Ask before you build it. If three of ten say yes, build it. If zero do,
you have a popular free tool and no business yet — which is fine and worth
knowing before you spend a month on a dashboard.

Target shape: 5–40 engineers, Python or TypeScript, already using Claude Code or
Cursor daily, and either fintech or EU/UK. Those two verticals have the strongest
reasons — money correctness and local-only processing — and the shortest argument.

### (b) Rule-authoring as a service — the part that pays now

This is worth taking seriously, because it fits your actual situation better than
a SaaS does. You are a freelancer who already sells research and writing. Turning
a company's post-mortems and architecture decisions into tested, documented,
enforced rules **is research and writing**, with a deliverable that happens to be
YAML.

> **Tribal Knowledge Audit** — I read your last 12 months of incidents, your
> `CLAUDE.md`, and your architecture decision records, and deliver a tested
> Astrict rule pack that enforces them in every developer's agent, plus a
> written report on the gaps. Fixed fee, 1–2 weeks.

$1,500–3,000 for a 20–40 person engineering team. Three of those a quarter is
real money, it is work you are already good at, and every engagement produces
rule packs and case studies that make the open-source product better. It also
inverts the usual solo-founder problem: you get paid to do customer discovery
instead of paying for it.

Sell it to the same people you were going to give free onboarding calls. Give the
30-minute version free; the audit is the paid upgrade.

---

## 5. What to deliberately not do

- **Do not build more language parsers.** Python plus strong TS/JS covers the
  overwhelming majority of teams using coding agents. Go, Java, Rust and C++ are
  already capped at NUDGE by the confidence system, which is the honest answer.
  Every hour on a fifth grammar is an hour not spent on `capture`.
- **Do not build a web dashboard before someone has paid for one.** The SARIF
  output already puts findings in GitHub's Security tab, which is a dashboard
  that Microsoft maintains for free.
- **Do not add an LLM to the detection path.** Determinism is the product. The
  moment a rule's verdict depends on a model, "the agent cannot argue with it"
  stops being true, and Guardian's adversarial-AI-review approach is a fight you
  cannot win on cost.
- **Do not chase enterprise logos yet.** A solo maintainer cannot pass a security
  questionnaire or an SLA negotiation, and the attempt will eat two months.

---

## 6. Scoreboard

| Phase | The one number | Target | Abandon-or-rethink threshold |
|---|---|---|---|
| 0 | Clean-machine install works | yes | — |
| 1 | Real violation found in a stranger's repo | ≥1 | — |
| 2 | Teams still installed after 14 days | 3 of 10 | 0 of 10 → positioning is wrong |
| 3 | GitHub stars, week 1 | 200 | <20 → rewrite the pitch, not the code |
| 4 | Teams saying yes to $199/mo | 3 of 10 asked | 0 → stay open-source, sell the audit |

The only metric that matters before Phase 4 is **still installed after two
weeks.** Stars are vanity, installs are curiosity, retention is the product
working.

---

## 7. Risks, named

| Risk | Honest assessment |
|---|---|
| **Name collision** with the other Astrict | Downgraded after checking dates. Your PyPI release is 10 Feb 2026; their npm `@astrict/cli` was created 10 Nov 2026, sits at v0.1.3, and points at a repo that was called `microCloud` until recently. You have nine months of priority and they are earlier-stage. Fix the `docs.astrict.dev` link in your metadata, grab a domain you control, and move on. Not a blocker. |
| **Anthropic or Cursor ships enforcement natively** | Likely within a year — issue #18660 is a direct request for it. Your moat is not the hook mechanism, it is the authority model, provenance UX, expiring bypasses and rule-authoring workflow. Build those, not the plumbing. |
| **Semgrep adds hierarchy and provenance to Guardian** | Cheap for them to do. Your defence is local-only, Apache-2.0, and being the tool for *non-security* rules — a lane Guardian's positioning makes awkward to enter. |
| **Teams have no tribal knowledge written down** | The real adoption blocker, and the reason `capture` is joint-first. |
| **Solo-maintainer bus factor** | Blocks enterprise deals outright. Apache-2.0 plus a public rule-pack repo is the honest mitigation: the rules survive you even if the tool stalls. |
| **A false positive at BLOCK severity** | Tool-killing. `astrict test`, mandatory `test_cases` on BLOCK rules, and confidence-capped severity are the defences already built. Keep them non-negotiable. |

---

## 8. This week

1. Yank 2.0.0.
2. Publish 2.1.0.
3. Make the repo public; fix the PyPI links.
4. Resolve the name collision.
5. Record the GIF.
6. Post one comment, not a link, in the Claude Code #18660 thread.

On #18660, a correction worth carrying: the author is a real estate
professional building an 82,000-line TypeScript app through Claude Code, and the
thread has two comments. He is not your buyer and it is not a busy thread. Its
value is as *evidence of demand shape* — a stranger independently specified
mandatory-vs-advisory rules, a pre-completion review, hook integration and
compliance confirmation, which is four for four against what Astrict ships — and
as a free quote for the launch post. Ten minutes, not a lead.

The real cheapest test of the thesis is still Phase 2's gate: get it installed on
someone else's repository and see whether it is still there in two weeks.
