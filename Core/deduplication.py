"""Thin wrapper — canonical implementation lives in zen_core_libs.rag.deduplication."""
from typing import Dict, List, Tuple

from zen_core_libs.rag.deduplication import *  # noqa: F401,F403
from zen_core_libs.rag.deduplication import ContentDeduplicator as _CoreContentDeduplicator


class ContentDeduplicator(_CoreContentDeduplicator):
    """ZEN_AI_RAG ContentDeduplicator with legacy normalization and strategy fallback."""

    def _normalize_text(self, text: str) -> str:
        """Collapse whitespace and normalize line endings."""
        return " ".join(text.replace("\r\n", "\n").replace("\r", "\n").split()).strip()

    def deduplicate(self, strategy: str = "keep_first") -> Tuple[List[Dict], List[Dict]]:
        """Remove duplicates, falling back to ``keep_first`` for unknown strategies."""
        if strategy not in {"keep_first", "keep_last", "keep_best"}:
            strategy = "keep_first"
        return super().deduplicate(strategy)
