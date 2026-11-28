"""
Astrict Parser — Tree-sitter AST wrapper.

Rewritten for modern tree-sitter (>=0.25) using the individual
``tree_sitter_<lang>`` grammar packages.

Design rules learned the hard way:

1. Grammars are loaded LAZILY and PER LANGUAGE. Loading eight grammars to
   lint one Python file wasted most of the startup budget, and the agent
   hooks have a <100ms budget.
2. A missing grammar is NEVER silently swallowed. The previous
   implementation caught ImportError, set ``_initialized = True`` and then
   returned ``None`` from ``parse_file`` forever — so every scan reported
   zero violations and exited 0. A linter that silently passes everything
   is worse than no linter. We raise ``GrammarUnavailable`` and let the
   caller decide to report it.
3. Queries are compiled once and cached, keyed by (language, query text).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Optional

from .model import EXTENSION_TO_LANGUAGE

logger = logging.getLogger(__name__)


class GrammarUnavailable(RuntimeError):
    """Raised when a tree-sitter grammar for a language cannot be loaded."""


# language -> (pip distribution, python module, attribute path)
# TypeScript ships two grammars in one module, hence the attribute path.
_GRAMMAR_SPECS: dict[str, tuple[str, str, str]] = {
    "python": ("tree-sitter-python", "tree_sitter_python", "language"),
    "javascript": ("tree-sitter-javascript", "tree_sitter_javascript", "language"),
    "typescript": ("tree-sitter-typescript", "tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree-sitter-typescript", "tree_sitter_typescript", "language_tsx"),
    "go": ("tree-sitter-go", "tree_sitter_go", "language"),
    "java": ("tree-sitter-java", "tree_sitter_java", "language"),
    "rust": ("tree-sitter-rust", "tree_sitter_rust", "language"),
    "c": ("tree-sitter-c", "tree_sitter_c", "language"),
    "cpp": ("tree-sitter-cpp", "tree_sitter_cpp", "language"),
}


@lru_cache(maxsize=None)
def _load_language(language: str):
    """Load and cache a tree_sitter.Language. Raises GrammarUnavailable."""
    from tree_sitter import Language

    spec = _GRAMMAR_SPECS.get(language)
    if spec is None:
        raise GrammarUnavailable(f"Astrict has no grammar mapping for {language!r}")

    dist, module_name, attr = spec
    try:
        module = __import__(module_name)
    except ImportError as exc:  # pragma: no cover - env specific
        raise GrammarUnavailable(
            f"Grammar for {language} is not installed. Install it with: pip install {dist}"
        ) from exc

    try:
        return Language(getattr(module, attr)())
    except Exception as exc:
        raise GrammarUnavailable(f"Could not initialise {language} grammar: {exc}") from exc


@lru_cache(maxsize=None)
def _load_parser(language: str):
    from tree_sitter import Parser

    return Parser(_load_language(language))


@lru_cache(maxsize=512)
def _compile_query(language: str, query_text: str):
    """Compile and cache a tree-sitter query."""
    from tree_sitter import Query

    return Query(_load_language(language), query_text)


class Parser:
    """Multi-language AST parser using tree-sitter."""

    def available_languages(self) -> list[str]:
        """Languages whose grammars are importable right now."""
        out = []
        for lang in _GRAMMAR_SPECS:
            if lang == "tsx":
                continue
            try:
                _load_language(lang)
                out.append(lang)
            except GrammarUnavailable:
                pass
        return out

    def detect_language(self, file_path: str | Path) -> Optional[str]:
        """Detect language from file extension."""
        ext = Path(file_path).suffix.lower()
        return EXTENSION_TO_LANGUAGE.get(ext)

    def parse_file(self, file_path: str | Path) -> Optional["ParsedFile"]:
        """Parse a source file. Returns None only if the file is unreadable
        or the type is unsupported; grammar problems raise."""
        path = Path(file_path)
        language = self.detect_language(path)
        if not language:
            return None
        try:
            source = path.read_bytes()
        except OSError as exc:
            logger.warning("Could not read %s: %s", path, exc)
            return None
        return self.parse_source(source, language, path=path)

    def parse_source(
        self,
        source: bytes | str,
        language: str,
        path: Optional[Path] = None,
    ) -> "ParsedFile":
        """Parse source bytes/text. Raises GrammarUnavailable if the grammar
        is missing — callers surface that rather than reporting a clean scan."""
        if isinstance(source, str):
            source = source.encode("utf-8")
        # TypeScript files with JSX need the tsx grammar.
        grammar_lang = language
        if language == "typescript" and path is not None and path.suffix.lower() == ".tsx":
            grammar_lang = "tsx"
        tree = _load_parser(grammar_lang).parse(source)
        return ParsedFile(
            path=path or Path("<snippet>"),
            language=language,
            grammar_language=grammar_lang,
            tree=tree,
            source=source,
        )


class ParsedFile:
    """A parsed source file with its AST and helpers."""

    __slots__ = (
        "path",
        "language",
        "grammar_language",
        "tree",
        "source",
        "_source_text",
        "_lines",
    )

    def __init__(
        self,
        path: Path,
        language: str,
        grammar_language: str,
        tree: object,
        source: bytes,
    ) -> None:
        self.path = path
        self.language = language
        self.grammar_language = grammar_language
        self.tree = tree
        self.source = source
        self._source_text: Optional[str] = None
        self._lines: Optional[list[str]] = None

    @property
    def source_text(self) -> str:
        if self._source_text is None:
            self._source_text = self.source.decode("utf-8", errors="replace")
        return self._source_text

    @property
    def lines(self) -> list[str]:
        if self._lines is None:
            self._lines = self.source_text.splitlines()
        return self._lines

    @property
    def root_node(self):
        return self.tree.root_node

    @property
    def has_errors(self) -> bool:
        """True when the file does not parse cleanly. Rules that depend on
        structure should be suppressed on broken files rather than guessing —
        agents write half-finished files constantly."""
        return self.root_node.has_error

    def get_line(self, line_number: int) -> str:
        idx = line_number - 1
        if 0 <= idx < len(self.lines):
            return self.lines[idx]
        return ""

    def node_text(self, node) -> str:
        return self.source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    # Kept for backwards compatibility with the 2.0.0 call sites.
    find_node_text = node_text

    def walk(self) -> Iterator:
        """Iteratively walk every node. Iterative, not recursive: agent-generated
        files can nest deeply enough to blow the Python stack."""
        cursor = self.tree.walk()
        reached_end = False
        while not reached_end:
            yield cursor.node
            if cursor.goto_first_child():
                continue
            if cursor.goto_next_sibling():
                continue
            while True:
                if not cursor.goto_parent():
                    reached_end = True
                    break
                if cursor.goto_next_sibling():
                    break

    def find_nodes(self, node_type: str) -> list:
        return [n for n in self.walk() if n.type == node_type]

    def captures(self, query_text: str) -> dict[str, list]:
        """Run a tree-sitter query, returning {capture_name: [nodes]}."""
        from tree_sitter import QueryCursor

        query = _compile_query(self.grammar_language, query_text)
        return QueryCursor(query).captures(self.root_node)

    def run_query(self, query_text: str) -> list[tuple]:
        """Legacy shim: flat list of (node, capture_name)."""
        out: list[tuple] = []
        for name, nodes in self.captures(query_text).items():
            out.extend((node, name) for node in nodes)
        return out

    def enclosing_function(self, node):
        """Nearest enclosing function node, for scope-limited symbol tracking."""
        func_types = {
            "function_definition",
            "function_declaration",
            "method_definition",
            "function_item",
            "method_declaration",
            "arrow_function",
            "function_expression",
        }
        cur = node.parent
        while cur is not None:
            if cur.type in func_types:
                return cur
            cur = cur.parent
        return None


_parser: Optional[Parser] = None


def get_parser() -> Parser:
    global _parser
    if _parser is None:
        _parser = Parser()
    return _parser
