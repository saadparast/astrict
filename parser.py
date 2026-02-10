"""
Astrict Parser — Tree-sitter AST wrapper.

Converts source code into syntax trees for deterministic,
language-aware analysis. Supports Python, JavaScript, TypeScript,
Go, and Java.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from model import EXTENSION_TO_LANGUAGE, LANGUAGE_CAPABILITIES

logger = logging.getLogger(__name__)

# Tree-sitter language name mapping
_TS_LANGUAGE_MAP: dict[str, str] = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "go": "go",
    "java": "java",
}


class Parser:
    """
    Multi-language AST parser using tree-sitter.

    Provides a unified interface for parsing source files across
    all supported languages.
    """

    def __init__(self) -> None:
        self._parsers: dict[str, object] = {}
        self._languages: dict[str, object] = {}
        self._initialized = False

    def _ensure_init(self) -> None:
        """Lazy-initialize tree-sitter (import is slow)."""
        if self._initialized:
            return

        try:
            from tree_sitter_languages import get_language, get_parser

            for lang_name, ts_name in _TS_LANGUAGE_MAP.items():
                try:
                    self._languages[lang_name] = get_language(ts_name)
                    self._parsers[lang_name] = get_parser(ts_name)
                    logger.debug(f"Loaded tree-sitter grammar: {lang_name}")
                except Exception as e:
                    logger.warning(f"Could not load grammar for {lang_name}: {e}")

            self._initialized = True
            logger.info(
                f"Parser initialized with {len(self._parsers)} languages: "
                f"{', '.join(self._parsers.keys())}"
            )
        except ImportError:
            logger.error(
                "tree-sitter-languages not installed. "
                "Install with: pip install tree-sitter-languages"
            )
            self._initialized = True  # Don't retry

    @property
    def supported_languages(self) -> list[str]:
        """Languages with loaded grammars."""
        self._ensure_init()
        return list(self._parsers.keys())

    def detect_language(self, file_path: str | Path) -> Optional[str]:
        """Detect language from file extension."""
        ext = Path(file_path).suffix.lower()
        return EXTENSION_TO_LANGUAGE.get(ext)

    def parse_file(self, file_path: str | Path) -> Optional["ParsedFile"]:
        """Parse a source file and return the AST."""
        self._ensure_init()

        path = Path(file_path)
        if not path.exists():
            logger.warning(f"File not found: {path}")
            return None

        language = self.detect_language(path)
        if not language:
            logger.debug(f"Unsupported file type: {path.suffix}")
            return None

        if language not in self._parsers:
            logger.warning(f"No parser available for {language}")
            return None

        try:
            source = path.read_bytes()
            tree = self._parsers[language].parse(source)
            return ParsedFile(
                path=path,
                language=language,
                tree=tree,
                source=source,
                source_text=source.decode("utf-8", errors="replace"),
            )
        except Exception as e:
            logger.error(f"Failed to parse {path}: {e}")
            return None

    def parse_string(self, source: str, language: str) -> Optional[object]:
        """Parse a source string and return the tree-sitter tree."""
        self._ensure_init()

        if language not in self._parsers:
            return None

        try:
            return self._parsers[language].parse(source.encode("utf-8"))
        except Exception as e:
            logger.error(f"Failed to parse string as {language}: {e}")
            return None

    def query(self, language: str, query_string: str) -> Optional[object]:
        """Create a tree-sitter query for a language."""
        self._ensure_init()

        if language not in self._languages:
            return None

        try:
            from tree_sitter_languages import get_language
            lang = get_language(_TS_LANGUAGE_MAP[language])
            return lang.query(query_string)
        except Exception as e:
            logger.error(f"Invalid query for {language}: {e}")
            return None


class ParsedFile:
    """A parsed source file with its AST and metadata."""

    def __init__(
        self,
        path: Path,
        language: str,
        tree: object,
        source: bytes,
        source_text: str,
    ) -> None:
        self.path = path
        self.language = language
        self.tree = tree
        self.source = source
        self.source_text = source_text
        self._lines: Optional[list[str]] = None

    @property
    def lines(self) -> list[str]:
        """Source code split into lines (cached)."""
        if self._lines is None:
            self._lines = self.source_text.splitlines()
        return self._lines

    @property
    def root_node(self) -> object:
        """The root AST node."""
        return self.tree.root_node

    def get_line(self, line_number: int) -> str:
        """Get a specific line (1-indexed)."""
        idx = line_number - 1
        if 0 <= idx < len(self.lines):
            return self.lines[idx]
        return ""

    def get_line_range(self, start: int, end: int) -> str:
        """Get a range of lines (1-indexed, inclusive)."""
        return "\n".join(
            self.lines[max(0, start - 1):min(len(self.lines), end)]
        )

    def walk(self):
        """Walk the AST tree, yielding all nodes."""
        cursor = self.tree.walk()
        visited = set()

        def _walk(cursor):
            node = cursor.node
            node_id = id(node)
            if node_id in visited:
                return
            visited.add(node_id)

            yield node

            if cursor.goto_first_child():
                yield from _walk(cursor)
                while cursor.goto_next_sibling():
                    yield from _walk(cursor)
                cursor.goto_parent()

        yield from _walk(cursor)

    def find_nodes(self, node_type: str) -> list:
        """Find all nodes of a specific type."""
        return [n for n in self.walk() if n.type == node_type]

    def find_node_text(self, node) -> str:
        """Get the source text for an AST node."""
        return self.source[node.start_byte:node.end_byte].decode(
            "utf-8", errors="replace"
        )

    def run_query(self, query_string: str) -> list[tuple]:
        """
        Run a tree-sitter query and return matches.

        Returns list of (capture_name, node) tuples.
        """
        try:
            from tree_sitter_languages import get_language
            lang = get_language(_TS_LANGUAGE_MAP.get(self.language, self.language))
            query = lang.query(query_string)
            return query.captures(self.root_node)
        except Exception as e:
            logger.error(f"Query failed on {self.path}: {e}")
            return []


# Singleton parser instance
_parser: Optional[Parser] = None


def get_parser() -> Parser:
    """Get or create the global parser instance."""
    global _parser
    if _parser is None:
        _parser = Parser()
    return _parser
