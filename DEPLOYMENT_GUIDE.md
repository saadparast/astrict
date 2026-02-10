# 🚀 Astrict — Complete Setup, Testing & Publishing Guide

**From local development to PyPI, VS Code Marketplace, and GitHub Actions Marketplace.**

---

## 📋 TABLE OF CONTENTS

1. [Prerequisites](#1-prerequisites)
2. [Local Project Setup](#2-local-project-setup)
3. [Install Dependencies](#3-install-dependencies)
4. [Run Locally & Test](#4-run-locally--test)
5. [Publish to PyPI](#5-publish-to-pypi)
6. [Publish VS Code Extension](#6-publish-vs-code-extension)
7. [Publish GitHub Action](#7-publish-github-action)
8. [Setup GitHub Repository](#8-setup-github-repository)
9. [CI/CD Automated Releases](#9-cicd-automated-releases)
10. [Post-Launch Checklist](#10-post-launch-checklist)

---

## 1. PREREQUISITES

### Install on your machine:

```bash
# Python 3.11+ (required)
python --version   # Must be 3.11 or higher

# Node.js 18+ (for VS Code extension)
node --version

# Git
git --version
```

### Create accounts (if you don't have them):

| Service | URL | Purpose |
|---------|-----|---------|
| **PyPI** | https://pypi.org/account/register/ | Python package hosting |
| **TestPyPI** | https://test.pypi.org/account/register/ | Test publishing first |
| **VS Code Marketplace** | https://marketplace.visualstudio.com/manage | Extension publishing |
| **Azure DevOps** | https://dev.azure.com/ | Required for VS Code token |
| **GitHub** | https://github.com | You already have this |

---

## 2. LOCAL PROJECT SETUP

### Step 2.1: Create the project folder

```bash
# Option A: Fresh start (recommended)
mkdir astrict
cd astrict

# Copy ALL the files from the download into this folder
# The structure should look like:
# astrict/
# ├── astrict/          (Python package)
# ├── vscode-extension/ (VS Code extension)
# ├── .github/          (GitHub Actions)
# ├── tests/
# ├── pyproject.toml
# ├── README.md
# └── ...
```

### Step 2.2: Initialize Git

```bash
cd astrict
git init
git add .
git commit -m "Initial release: Astrict v2.0.0"
```

### Step 2.3: Connect to GitHub

```bash
# Create a NEW repo on GitHub called "astrict" (or rename existing IntentGuard)
# Then:
git remote add origin https://github.com/saadparast/astrict.git
git branch -M main
git push -u origin main
```

> **If renaming from IntentGuard:**
> Go to GitHub → IntentGuard repo → Settings → Repository name → Change to "astrict"
> Then update the remote:
> ```bash
> git remote set-url origin https://github.com/saadparast/astrict.git
> ```

---

## 3. INSTALL DEPENDENCIES

### Step 3.1: Create virtual environment

```bash
# Create venv
python -m venv venv

# Activate it
# Windows:
venv\Scripts\activate
# Mac/Linux:
source venv/bin/activate
```

### Step 3.2: Install project in development mode

```bash
# Install all dependencies + the project itself in editable mode
pip install -e ".[dev]"

# This installs:
# - tree-sitter, tree-sitter-languages (AST parsing)
# - ruamel.yaml (YAML with comments)
# - typer, rich (CLI)
# - pygls (LSP server)
# - pydantic (data validation)
# - gitpython (git integration)
# - pytest, black, ruff, mypy (dev tools)
```

### Step 3.3: Verify installation

```bash
# This should work after install:
astrict --version
# Output: Astrict v2.0.0

astrict --help
# Should show all commands
```

**If `astrict` command not found:**
```bash
# Try running directly:
python -m astrict.cli.main --version

# Or check that scripts are on PATH:
pip show astrict | grep Location
```

---

## 4. RUN LOCALLY & TEST

### Step 4.1: Initialize Astrict in a test project

```bash
# Create a test project
mkdir ~/test-project
cd ~/test-project

# Initialize .astrict/ directory
astrict init

# This creates:
# .astrict/
# ├── global.yaml    (security rules)
# ├── team.yaml      (tribal knowledge)
# └── personal.yaml  (your habits, git-ignored)
```

### Step 4.2: Create test files with violations

```bash
# Create a Python file with intentional violations
mkdir -p src

cat > src/bad_code.py << 'EOF'
# This file has intentional violations for testing

import os
import os.path  # Should use pathlib

# GLOBAL violation: hardcoded secret
API_KEY = "sk-abc123456789secretkey"

# GLOBAL violation: eval usage
result = eval("1 + 2")

# GLOBAL violation: float for money
price = 19.99
total_amount = 49.95

# TEAM violation: no timeout
import requests
response = requests.get("https://api.example.com/data")

# TEAM violation: console-like logging with sensitive data
print(f"User logged in with password: {password}")

# Personal: debug import
import pdb
EOF

cat > src/bad_code.js << 'EOF'
// JavaScript violations

// TEAM violation: console.log with sensitive data
function login(user, password) {
    console.log("User logged in with password: " + password);
    return true;
}

// Should use const, not var
var count = 0;
EOF
```

### Step 4.3: Run scan

```bash
# Basic scan
astrict scan

# Verbose scan (shows author, rationale, incident)
astrict scan --verbose

# JSON output
astrict scan --format json

# GitHub Actions format
astrict scan --format github

# Only global rules
astrict scan --layer global

# Explain a specific rule
astrict explain global.no-hardcoded-secrets

# Show supported languages
astrict langs

# Validate your rules
astrict validate

# Generate audit report
astrict audit --output report.json
cat report.json
```

### Step 4.4: Run automated tests

```bash
# Go back to the astrict source directory
cd ~/astrict   # (wherever your astrict source code is)

# Run all tests
pytest

# Run with coverage
pytest --cov=astrict --cov-report=term-missing

# Run specific test file
pytest tests/unit/test_core.py -v

# Run linters
black --check astrict/
ruff check astrict/
mypy astrict/
```

### Step 4.5: Test the VS Code extension locally

```bash
# Go to the extension directory
cd vscode-extension

# Install dependencies
npm install

# Compile TypeScript
npm run compile

# Option 1: Press F5 in VS Code to launch Extension Development Host
# Option 2: Package it manually:
npx vsce package
# This creates: astrict-2.0.0.vsix

# Install the .vsix locally:
code --install-extension astrict-2.0.0.vsix
```

---

## 5. PUBLISH TO PyPI

### Step 5.1: Setup PyPI API tokens

```bash
# Go to https://pypi.org/manage/account/
# → "API tokens" → "Add API token"
# → Token name: "astrict-upload"
# → Scope: "Entire account" (first time) or project-specific later
# → Copy the token (starts with "pypi-")

# Do the same on TestPyPI:
# https://test.pypi.org/manage/account/
```

### Step 5.2: Configure credentials

```bash
# Create ~/.pypirc file:
cat > ~/.pypirc << 'EOF'
[distutils]
index-servers =
    pypi
    testpypi

[pypi]
username = __token__
password = pypi-YOUR-REAL-PYPI-TOKEN-HERE

[testpypi]
username = __token__
password = pypi-YOUR-TEST-PYPI-TOKEN-HERE
EOF

# Secure the file
chmod 600 ~/.pypirc
```

### Step 5.3: Install build tools

```bash
pip install build twine
```

### Step 5.4: Build the package

```bash
# Make sure you're in the astrict root directory
cd ~/astrict

# Clean old builds
rm -rf dist/ build/ *.egg-info

# Build
python -m build

# This creates:
# dist/
# ├── astrict-2.0.0.tar.gz        (source distribution)
# └── astrict-2.0.0-py3-none-any.whl  (wheel)
```

### Step 5.5: Test on TestPyPI first (IMPORTANT!)

```bash
# Upload to TestPyPI
twine upload --repository testpypi dist/*

# Test installing from TestPyPI
pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ astrict

# Verify it works
astrict --version
astrict --help

# If everything works, uninstall the test version
pip uninstall astrict
```

### Step 5.6: Publish to real PyPI

```bash
# Upload to PyPI (THE REAL ONE - this is permanent!)
twine upload dist/*

# Output should show:
# Uploading astrict-2.0.0.tar.gz
# Uploading astrict-2.0.0-py3-none-any.whl
# View at: https://pypi.org/project/astrict/2.0.0/
```

### Step 5.7: Verify

```bash
# Wait 1-2 minutes, then:
pip install astrict

# Test
astrict --version
# Should show: Astrict v2.0.0
```

> **⚠️ IMPORTANT:** PyPI package names are permanent. Once you upload `astrict`,
> the name is reserved forever. Make sure the name is available first:
> Visit https://pypi.org/project/astrict/ — if it shows 404, the name is free.

---

## 6. PUBLISH VS CODE EXTENSION

### Step 6.1: Create a publisher on VS Code Marketplace

```
1. Go to: https://marketplace.visualstudio.com/manage
2. Sign in with your Microsoft/Azure account
3. Click "Create publisher"
4. Publisher ID: "astrict" (or "saadparast")
5. Display name: "Astrict"
```

### Step 6.2: Create a Personal Access Token (PAT)

```
1. Go to: https://dev.azure.com/
2. Click your profile icon → "Personal access tokens"
3. Click "New Token"
   - Name: "vscode-marketplace"
   - Organization: "All accessible organizations"
   - Expiration: 1 year
   - Scopes: Click "Custom defined" →
     Check "Marketplace" → "Manage" (full access)
4. Click "Create"
5. COPY THE TOKEN (you won't see it again!)
```

### Step 6.3: Update package.json publisher

Open `vscode-extension/package.json` and make sure the `publisher` matches
your VS Code Marketplace publisher ID:

```json
{
  "publisher": "saadparast",
  ...
}
```

### Step 6.4: Create an extension icon

Save a 128x128 PNG icon as `vscode-extension/icon.png`.
(Use your Astrict logo/shield icon)

### Step 6.5: Build and publish

```bash
cd vscode-extension

# Install dependencies
npm install

# Compile
npm run compile

# Login to vsce (use the PAT from step 6.2)
npx vsce login YOUR_PUBLISHER_ID
# Paste your Personal Access Token when prompted

# Package (creates .vsix file for testing)
npx vsce package

# PUBLISH to marketplace
npx vsce publish

# Output:
# Publishing astrict@2.0.0...
# Successfully published astrict@2.0.0!
# https://marketplace.visualstudio.com/items?itemName=saadparast.astrict
```

### Step 6.6: Verify

```
1. Open VS Code
2. Go to Extensions (Ctrl+Shift+X)
3. Search "Astrict"
4. Your extension should appear!
```

> **Note:** It takes 5-10 minutes for new extensions to appear in search.

---

## 7. PUBLISH GITHUB ACTION

### Step 7.1: The action is already in your repo

The file `.github/workflows/action.yml` is your GitHub Action.
Users reference it from their own repos.

### Step 7.2: Create a GitHub Release

```bash
# Tag the release
git tag -a v2.0.0 -m "Astrict v2.0.0 — Full release"
git push origin v2.0.0
```

Then on GitHub:
```
1. Go to your repo → Releases → "Create a new release"
2. Tag: v2.0.0
3. Title: "Astrict v2.0.0 — Your Team's Memory, Automated"
4. Description: (copy from release notes below)
5. Click "Publish release"
```

### Step 7.3: (Optional) Publish to GitHub Actions Marketplace

```
1. In your repo, edit action.yml at the root level
   (copy .github/workflows/action.yml to ./action.yml)
2. Go to repo → Releases → your release
3. Click "Publish this action to the GitHub Marketplace"
4. Fill in category: "Code Quality"
5. Publish
```

### Step 7.4: Users can now use it

```yaml
# In any repo's .github/workflows/astrict.yml:
name: Astrict Check
on: [pull_request]
jobs:
  astrict:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: saadparast/astrict@v2
        with:
          fail-on-block: 'true'
          post-pr-comment: 'true'
```

---

## 8. SETUP GITHUB REPOSITORY

### Step 8.1: Repository settings

```
Go to: GitHub → astrict repo → Settings

1. General:
   - Description: "Hierarchical static analysis engine. Tribal knowledge, 
     AI code safety, business logic enforcement."
   - Website: https://pypi.org/project/astrict/
   - Topics: python, security, static-analysis, ast, tree-sitter, 
     tribal-knowledge, ai-code-safety, devtools, linter, compliance

2. Branches:
   - Add branch protection rule for "main":
     ✅ Require pull request reviews
     ✅ Require status checks to pass
     ✅ Require conversation resolution

3. Actions:
   - Allow all actions
```

### Step 8.2: Add repository secrets

```
Go to: Settings → Secrets and variables → Actions → New repository secret

Add these secrets:
- PYPI_API_TOKEN    = (your PyPI token)
- VSCE_PAT          = (your VS Code marketplace PAT)
```

### Step 8.3: Add topics

```
On your repo main page, click the gear icon next to "About" and add topics:
python, security, static-analysis, ast, tree-sitter, ai-code-safety,
tribal-knowledge, devtools, linter, compliance, code-review
```

---

## 9. CI/CD AUTOMATED RELEASES

### Step 9.1: Create the CI workflow

Create `.github/workflows/ci.yml` in your repo:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.12"]

    steps:
      - uses: actions/checkout@v4
      
      - name: Set up Python ${{ matrix.python-version }}
        uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      
      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -e ".[dev]"
      
      - name: Lint with ruff
        run: ruff check astrict/
      
      - name: Type check with mypy
        run: mypy astrict/ --ignore-missing-imports
      
      - name: Run tests
        run: pytest --cov=astrict --cov-report=xml
      
      - name: Self-scan with Astrict
        run: astrict scan . || true
```

### Step 9.2: Create the release workflow

Create `.github/workflows/release.yml`:

```yaml
name: Release to PyPI

on:
  release:
    types: [published]

jobs:
  publish:
    runs-on: ubuntu-latest
    permissions:
      id-token: write  # Required for trusted publishing

    steps:
      - uses: actions/checkout@v4
      
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      
      - name: Install build tools
        run: pip install build twine
      
      - name: Build package
        run: python -m build
      
      - name: Publish to PyPI
        env:
          TWINE_USERNAME: __token__
          TWINE_PASSWORD: ${{ secrets.PYPI_API_TOKEN }}
        run: twine upload dist/*
      
      - name: Publish VS Code Extension
        run: |
          cd vscode-extension
          npm install
          npm run compile
          npx vsce publish -p ${{ secrets.VSCE_PAT }}
```

### Step 9.3: How to do a release

```bash
# 1. Update version in these files:
#    - pyproject.toml → version = "2.1.0"
#    - astrict/__init__.py → __version__ = "2.1.0"
#    - vscode-extension/package.json → "version": "2.1.0"

# 2. Commit
git add .
git commit -m "Bump version to 2.1.0"
git push

# 3. Tag
git tag -a v2.1.0 -m "Release v2.1.0"
git push origin v2.1.0

# 4. Create release on GitHub
# → The CI will automatically publish to PyPI + VS Code Marketplace
```

---

## 10. POST-LAUNCH CHECKLIST

### Immediate (Day 1)

- [ ] `pip install astrict` works from a clean machine
- [ ] `astrict --version` shows correct version
- [ ] `astrict init` creates .astrict/ directory
- [ ] `astrict scan` finds violations in test project
- [ ] VS Code extension installs from marketplace
- [ ] VS Code extension shows diagnostics in editor
- [ ] GitHub Action works in a test repo
- [ ] README renders correctly on PyPI and GitHub

### Week 1

- [ ] Write blog post: "Why Your Team's Knowledge Dies with Your Senior Dev"
- [ ] Post on Hacker News: "Show HN: Turn your production incidents into executable rules"
- [ ] Share on Reddit: r/Python, r/programming, r/devops
- [ ] Tweet/post about launch
- [ ] Add Astrict badge to your other repos

### Month 1

- [ ] Collect feedback from first users
- [ ] Fix bugs reported
- [ ] Add more rule templates (fintech, healthcare)
- [ ] Write "Capturing Tribal Knowledge" guide
- [ ] Identify 5 companies for pilot program

---

## 🔧 TROUBLESHOOTING

### "astrict command not found" after pip install
```bash
# Check if scripts directory is in PATH
python -m site --user-base
# Add the bin/ or Scripts/ subdirectory to your PATH

# Or run directly:
python -m astrict.cli.main --help
```

### "tree-sitter-languages failed to install"
```bash
# On Windows, you may need Visual C++ Build Tools:
# Download from: https://visualstudio.microsoft.com/visual-cpp-build-tools/

# On Mac:
xcode-select --install

# On Linux:
sudo apt-get install build-essential
```

### "twine upload fails with 403"
```bash
# Check your token is correct in ~/.pypirc
# Make sure username is exactly: __token__
# Make sure password starts with: pypi-

# For TestPyPI, use testpypi token, not pypi token
```

### "vsce publish fails"
```bash
# Make sure publisher in package.json matches your marketplace publisher
# Make sure PAT has Marketplace → Manage scope
# Token might be expired — create a new one
```

### PyPI name "astrict" is already taken
```bash
# Check: https://pypi.org/project/astrict/
# If taken, use alternatives:
#   - "astrict-cli"
#   - "astrict-engine"
#   - "py-astrict"
# Update name in pyproject.toml
```

---

## 📊 QUICK REFERENCE

### Commands

```bash
# Development
pip install -e ".[dev]"       # Install in dev mode
pytest                         # Run tests
black astrict/                 # Format code
ruff check astrict/           # Lint

# Usage
astrict init                   # Initialize project
astrict scan                   # Scan for violations
astrict scan --verbose         # With full context
astrict scan --format json     # JSON output
astrict explain <rule-id>      # Rule details
astrict validate               # Check rules
astrict audit -o report.json   # Compliance report
astrict langs                  # Language support

# Publishing
python -m build                # Build package
twine upload --repository testpypi dist/*   # Test publish
twine upload dist/*            # Real publish
npx vsce package               # Build VS Code extension
npx vsce publish               # Publish extension
```

### Key Files to Update for New Versions

| File | Field |
|------|-------|
| `pyproject.toml` | `version = "X.Y.Z"` |
| `astrict/__init__.py` | `__version__ = "X.Y.Z"` |
| `vscode-extension/package.json` | `"version": "X.Y.Z"` |

---

**You're ready to ship! 🚀**
