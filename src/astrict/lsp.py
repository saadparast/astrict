"""
Astrict LSP Server — Language Server Protocol implementation.

Provides real-time analysis in VS Code (and other LSP-capable editors).
Uses pygls for the protocol, reuses the core engine for analysis.

Features:
- Real-time diagnostics as you type
- Hover shows rule context (author, incident, rationale)
- Code actions for quick fixes
"""

from __future__ import annotations

import logging
import json
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def create_server():
    """Create and configure the Astrict LSP server."""
    try:
        from pygls.server import LanguageServer
        from lsprotocol import types
    except ImportError:
        logger.error(
            "pygls not installed. Install with: pip install pygls"
        )
        return None

    server = LanguageServer("astrict-server", "v2.0.0")
    _engine = None
    _rules = []
    _rule_map = {}  # rule_id -> Rule for hover lookups

    def _get_engine():
        nonlocal _engine
        if _engine is None:
            from astrict.core.engine import Engine
            _engine = Engine()
        return _engine

    def _load_rules(root_uri: str):
        nonlocal _rules, _rule_map
        from astrict.rules.loader import RuleLoader

        if root_uri:
            root_path = root_uri.replace("file://", "")
            loader = RuleLoader()
            _rules = loader.load_project(root_path)
            _rule_map = {r.id: r for r in _rules}
            logger.info(f"Loaded {len(_rules)} rules from {root_path}")

    @server.feature(types.INITIALIZE)
    def on_initialize(params: types.InitializeParams):
        if params.root_uri:
            _load_rules(params.root_uri)
        return types.InitializeResult(
            capabilities=types.ServerCapabilities(
                text_document_sync=types.TextDocumentSyncOptions(
                    open_close=True,
                    change=types.TextDocumentSyncKind.Full,
                ),
                hover_provider=True,
                code_action_provider=True,
            )
        )

    @server.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def on_open(params: types.DidOpenTextDocumentParams):
        _scan_and_publish(params.text_document.uri, server)

    @server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def on_change(params: types.DidChangeTextDocumentParams):
        _scan_and_publish(params.text_document.uri, server)

    @server.feature(types.TEXT_DOCUMENT_DID_SAVE)
    def on_save(params: types.DidSaveTextDocumentParams):
        _scan_and_publish(params.text_document.uri, server)

    def _scan_and_publish(uri: str, server):
        """Scan a file and publish diagnostics."""
        from lsprotocol import types

        file_path = uri.replace("file://", "")
        engine = _get_engine()

        try:
            violations = engine.scan_file(file_path, _rules)
            diagnostics = []

            for v in violations:
                severity_map = {
                    "BLOCK": types.DiagnosticSeverity.Error,
                    "WARN": types.DiagnosticSeverity.Warning,
                    "NUDGE": types.DiagnosticSeverity.Information,
                }
                sev = severity_map.get(
                    v.effective_severity.name,
                    types.DiagnosticSeverity.Warning,
                )

                # Build message with context
                msg_parts = [v.rule.message.strip()]
                if v.rule.provenance.author != "unknown":
                    msg_parts.append(f"Author: {v.rule.provenance.author}")
                if v.rule.provenance.incident:
                    msg_parts.append(f"Incident: {v.rule.provenance.incident}")
                if v.rule.is_ai_safety_rule:
                    msg_parts.append("🤖 AI Code Safety Rule")

                message = " | ".join(msg_parts)

                diag = types.Diagnostic(
                    range=types.Range(
                        start=types.Position(
                            line=max(0, v.line - 1),
                            character=max(0, v.column - 1),
                        ),
                        end=types.Position(
                            line=max(0, v.end_line - 1) if v.end_line else max(0, v.line - 1),
                            character=v.end_column if v.end_column else 100,
                        ),
                    ),
                    severity=sev,
                    source="astrict",
                    code=v.rule.id,
                    message=message,
                    data={"rule_id": v.rule.id},
                )
                diagnostics.append(diag)

            server.publish_diagnostics(uri, diagnostics)

        except Exception as e:
            logger.error(f"Error scanning {file_path}: {e}")

    @server.feature(types.TEXT_DOCUMENT_HOVER)
    def on_hover(params: types.HoverParams):
        """Show rule context on hover (author, incident, rationale)."""
        from lsprotocol import types

        uri = params.text_document.uri
        # Find if there's a violation at this position
        file_path = uri.replace("file://", "")
        engine = _get_engine()

        try:
            violations = engine.scan_file(file_path, _rules)
            line = params.position.line + 1

            for v in violations:
                if v.line == line:
                    # Build rich hover content
                    parts = [
                        f"### 🛡️ Astrict: {v.rule.id}\n",
                        f"**Layer:** {v.rule.layer.name} | "
                        f"**Severity:** {v.effective_severity.name}\n",
                    ]

                    if v.rule.provenance.author != "unknown":
                        parts.append(f"**Author:** {v.rule.provenance.author}\n")

                    if v.rule.provenance.incident:
                        parts.append(f"**🔥 Incident:** {v.rule.provenance.incident}\n")

                    if v.rule.provenance.rationale:
                        parts.append(f"\n**Why this rule exists:**\n{v.rule.provenance.rationale}\n")

                    if v.rule.message:
                        parts.append(f"\n---\n{v.rule.message.strip()}\n")

                    if v.rule.provenance.decision_pr:
                        parts.append(f"\n📋 Decision: {v.rule.provenance.decision_pr}")

                    if v.rule.is_ai_safety_rule:
                        parts.append(f"\n🤖 **AI Code Safety Rule** — Common in AI-generated code")

                    if v.severity_capped:
                        parts.append(f"\nℹ️ {v.cap_reason}")

                    return types.Hover(
                        contents=types.MarkupContent(
                            kind=types.MarkupKind.Markdown,
                            value="\n".join(parts),
                        )
                    )
        except Exception as e:
            logger.error(f"Hover error: {e}")

        return None

    return server


def start_server() -> None:
    """Start the Astrict LSP server (used by VS Code extension)."""
    server = create_server()
    if server:
        server.start_io()


if __name__ == "__main__":
    start_server()
