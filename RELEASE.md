# Publishing Astrict — step by step

> **Locked out of PyPI?** If 2FA recovery is pending, do **Part 1 (GitHub)** and
> **Part 4 (test on real projects)** now, and leave Parts 0 and 3 until your
> account is back. Nothing in the GitHub path depends on PyPI. Two things to do
> in the meantime:
>
> 1. Keep the warning banner at the top of the README, so anyone who finds the
>    project does not install broken 2.0.0 from PyPI.
> 2. Use `pip install git+https://github.com/saadparast/astrict@v2.1.0` as the
>    install line everywhere — issues, posts, replies. It works today and needs
>    no PyPI access.
>
> Do **not** publish under a different project name to work around the lockout.
> A second name fragments your install base permanently, and the 2.1.0 tag on
> GitHub covers the gap fine.

Run these in order. Every command is copy-pasteable. The checks exist because
2.0.0 published a wheel with no code in it, and `pip install -e .` cannot
detect that.

---

## Part 0 — What "yanking" means  *(needs PyPI access)*

PyPI does not let you replace a release. Once `2.0.0` exists, that version
number is burned forever — you cannot delete it and re-upload different files
under the same number. Deleting it outright is also the wrong move: anyone with
`astrict==2.0.0` pinned in a lockfile would get a hard install failure.

Yanking is the middle path. PyPI describes it as a
**"non-destructive alternative to deletion."** A yanked release stays on the
index but installers skip it when resolving a version — *unless* it is the only
release matching an exact `==` or `===` pin, in which case it still installs.

So after you yank 2.0.0 and publish 2.1.0:

| Someone runs | What they get |
|---|---|
| `pip install astrict` | 2.1.0 |
| `pip install astrict==2.0.0` | 2.0.0 still, with a warning — pins keep working |
| An existing lockfile pinned to 2.0.0 | Keeps resolving, does not break |

That is exactly what you want for a broken release: new users stop landing on
it, existing pins do not shatter.

### How to yank

1. Go to `https://pypi.org/manage/project/astrict/releases/`
2. Click **Options** next to `2.0.0`
3. Click **Yank**
4. Confirm, and **give a reason** — it is shown on the release page and served
   through the index API that installers read. Use:

   > Broken release: the distribution contained no package code, so the CLI
   > failed on import. Use 2.1.0.

Do not skip the reason. It is the difference between a user thinking the project
is abandoned and knowing there is a working version.

**Order matters:** publish 2.1.0 *first*, then yank 2.0.0. If you yank first,
there is a window where `pip install astrict` has nothing good to resolve to.

---

## Part 1 — Publish the GitHub repo  *(do this now)*

The new layout differs enough from the old flat one that it is worth committing
deliberately rather than dropping files on top.

```bash
cd ~/path/to/astrict       # your working copy

# 1. Confirm no virtualenv or build junk is tracked. This is what leaked into
#    the 2.0.0 sdist.
cat .gitignore             # should list venv/, dist/, build/, *.egg-info/
git rm -r --cached venv .venv dist build 2>/dev/null; true

# 2. Stage everything
git add -A
git status                 # READ THIS. No venv/, no dist/, no .env

# 3. Commit
git commit -m "Restructure to src layout, fix parser, add MCP server and agent hooks

- Move flat modules into src/astrict/ with relative imports; 2.0.0 shipped a
  wheel containing no package code because packages.find matched nothing.
- Replace tree_sitter_languages (uninstallable on 3.11+) with per-language
  grammars on the modern tree-sitter API. The old ImportError was swallowed,
  so every scan reported zero violations and exited 0.
- Add real AST handlers with intra-function symbol tracking, replacing the
  regex defaults.
- Add stdio MCP server, PreToolUse/PostToolUse/Stop agent hooks, expiring
  bypasses, SARIF output, astrict test, astrict capture.
- Relicense to Apache-2.0."

# 4. Push
git push origin main
```

### Make it public

GitHub web UI → **Settings** → scroll to **Danger Zone** → **Change repository
visibility** → **Make public**.

Then, still in Settings:

- **About** (gear icon, top right of the repo home): set the description to
  *"CLAUDE.md is context. Astrict is enforcement. Hierarchical AST rules with
  agent hooks and a local MCP server."* Add topics: `static-analysis`,
  `tree-sitter`, `mcp`, `claude-code`, `cursor`, `ai-code-safety`,
  `code-quality`, `devtools`.
- **Actions** → **General** → make sure Actions are enabled, so `ci.yml` runs.

### Tag the release

```bash
git tag -a v2.1.0 -m "v2.1.0 — first working release"
git push origin v2.1.0
```

Then GitHub → **Releases** → **Draft a new release** → pick tag `v2.1.0`.
Publishing that release is what triggers `.github/workflows/release.yml`.

---

## Part 2 — Verify before you publish anything

This is the part that would have caught 2.0.0. Do not skip it, and do not
substitute `pip install -e .` — an editable install resolves the package through
an absolute path to your source tree, so it works perfectly even when the built
artifact is empty.

```bash
# Clean slate
rm -rf dist build src/*.egg-info
python -m build

# 1. The wheel must actually contain code
python - <<'PY'
import glob, sys, zipfile
w = glob.glob("dist/*.whl")[0]
names = zipfile.ZipFile(w).namelist()
mods  = [n for n in names if n.startswith("astrict/") and n.endswith(".py")]
packs = [n for n in names if n.endswith(".yaml")]
print(f"{w}: {len(mods)} modules, {len(packs)} rule packs")
assert len(mods) > 10, f"WHEEL HAS NO CODE: {names}"
assert packs, "rule packs missing"
assert not any("venv/" in n for n in names), "a virtualenv leaked in"
print("wheel OK")
PY

# 2. The sdist must not carry a virtualenv
python - <<'PY'
import glob, os, tarfile
t = glob.glob("dist/*.tar.gz")[0]
names = tarfile.open(t).getnames()
mb = os.path.getsize(t) / 1e6
print(f"{t}: {mb:.2f} MB, {len(names)} entries")
assert not any("venv/" in n for n in names), "venv in sdist — use `prune venv`"
assert mb < 2, f"{mb:.1f} MB is far too big for a linter"
print("sdist OK")
PY

# 3. Metadata sanity
pip install twine
twine check dist/*

# 4. Install the real artifact into a clean venv and RUN it
rm -rf /tmp/verify && python -m venv /tmp/verify
/tmp/verify/bin/pip install dist/*.whl
/tmp/verify/bin/astrict --version
/tmp/verify/bin/astrict langs
/tmp/verify/bin/astrict test .
/tmp/verify/bin/astrict scan .

# 5. The MCP handshake must work from the installed artifact
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | /tmp/verify/bin/astrict mcp
```

If any of those fail, stop. Nothing goes to PyPI.

---

## Part 3 — Publish 2.1.0 to PyPI  *(needs PyPI access)*

### Recommended: Trusted Publishing (no API token anywhere)

PyPI can authenticate your GitHub Actions workflow directly, so you never store
a token in secrets. `release.yml` is already written for this.

1. Go to `https://pypi.org/manage/project/astrict/settings/publishing/`
2. **Add a new publisher** → GitHub:
   - Owner: `saadparast`
   - Repository: `astrict`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. GitHub repo → **Settings** → **Environments** → **New environment** → name it
   `pypi`
4. Publish the GitHub release from Part 1. The workflow runs the tests, rebuilds,
   re-verifies the artifact, and uploads.

### Fallback: manual upload with a token

```bash
# PyPI → Account settings → API tokens → Add API token
#   Scope: "Project: astrict"   (never account-wide)
twine upload dist/*
#   username: __token__
#   password: pypi-AgEIcHlwaS5vcmc...   (the whole token, including the prefix)
```

### Confirm it worked

```bash
sleep 60                       # index propagation
rm -rf /tmp/fresh && python -m venv /tmp/fresh
/tmp/fresh/bin/pip install astrict
/tmp/fresh/bin/astrict --version     # must print 2.1.0
```

**Now** go yank 2.0.0, per Part 0.

### Also fix the metadata links

While you are in the PyPI project settings, confirm the live metadata no longer
points `Documentation` at `docs.astrict.dev` — that domain serves a different
product. It is already removed from `pyproject.toml` in this tree, so publishing
2.1.0 fixes it, but check the rendered page afterwards.

---

## Part 4 — Test against a real open-source project  *(do this now)*

This is how you find out whether your rules are good, and it is the single most
convincing thing you can put in a launch post. Mature, heavily-reviewed code
should come back almost clean — so **every finding is either a real bug you
should report upstream, or a false positive you need to fix.**

```bash
mkdir -p ~/astrict-trials && cd ~/astrict-trials

# Grab real source. pip is the easiest way to get a release tarball.
pip download requests flask httpx --no-deps --no-binary :all: -d .
for f in *.tar.gz; do tar xzf "$f"; done

# Scan each one. Note: astrict resolves rules relative to the path you scan,
# so copy your ruleset in (or run `astrict init` inside each).
for d in */; do
  cp -r ~/path/to/astrict/.astrict "$d/.astrict" 2>/dev/null
  echo "=== $d"
  astrict scan "$d"
done
```

### How to read the results

Sort every finding into one of three buckets:

1. **False positive** → fix the rule, add the case to `pass:` in `test_cases`,
   re-run `astrict test`. This is the highest-value work you can do.
2. **True positive, intentionally done** → the code is deliberate. This is what
   expiring bypasses and path exclusions are for.
3. **True positive, genuinely worth fixing** → open an upstream issue. A real bug
   found in a well-known project is the best launch material there is, and it
   costs you nothing but the write-up.

### What the current rule set actually produced

Run on **requests 2.34.2** (11,526 lines) and **flask 3.1.3** (17,889 lines):

| | requests | flask |
|---|---|---|
| First run, whole tree | 119 findings | 4 findings |
| After fixes, source only | **0** | **3** |

The first run exposed two real problems, both now fixed in this tree:

- **114 of requests' 119 findings were in its own test suite** — calls without
  timeouts, in tests that are *meant* to have no timeout. Literally correct,
  entirely useless. `astrict init` now ships a default `.astrict/ignore` that
  excludes test paths, vendored code and generated files.
- **All three hash findings were false positives.** requests' HTTP Digest auth
  calls `hashlib.md5(x, usedforsecurity=False)` — mandated by RFC 2617, and the
  caller has explicitly declared it is not security-relevant. `call_forbidden`
  now supports `unless_kwarg` / `unless_kwarg_value` and the shipped rule
  honours Python's own exemption marker.

The three remaining flask findings are all genuine by the rules' own terms:
`eval` in `cli.py` and `exec` in `config.py` are deliberate (`from_pyfile`,
PYTHONSTARTUP) and would take a bypass; `hashlib.sha1` in `sessions.py` carries
no `usedforsecurity` marker, which is a fair thing to ask about.

**That is the number to put in your launch post:** 29,415 lines of mature,
heavily-reviewed Python, three findings, zero false positives. It is a far
stronger claim than any feature list, and it is checkable by anyone in two
minutes.

Keep a `trials/` note of each project you run against and what you fixed. After
five or six projects your rule packs are genuinely trustworthy, and you will
have earned the right to say so.
