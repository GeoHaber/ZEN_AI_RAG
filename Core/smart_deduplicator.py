"""Thin wrapper — canonical implementation lives in zen_core_libs.rag.smart_dedup."""
from __future__ import annotations

import hashlib
import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple

from zen_core_libs.rag.smart_dedup import *  # noqa: F401,F403
from zen_core_libs.rag.smart_dedup import (
    ConflictCandidate as _CoreConflictCandidate,
    SmartDeduplicator as _CoreSmartDeduplicator,
    _BOILERPLATE_PATTERNS,
)

_EXTRA_BOILERPLATE_RE = re.compile(
    r"(use\s+cookies|accept\s+all\s+cookies|cookie\s+policy|cookie\s+consent)",
    re.IGNORECASE,
)
_STRUCTURAL_NAV_RE = re.compile(
    r"^\s*(breadcrumb(\s+trail)?\s*:|page\s+\d+\s+of\s+\d+\s*$)",
    re.IGNORECASE,
)


class ConflictCandidate(_CoreConflictCandidate):
    """ConflictCandidate exposing IngestionConflictQueue-compatible attributes."""

    def __init__(
        self,
        chunk_a: Optional[Dict[str, Any]] = None,
        chunk_b: Optional[Dict[str, Any]] = None,
        similarity: float = 0.0,
        conflict_type: str = "potential_contradiction",
        *,
        new_text: Optional[str] = None,
        existing_text: Optional[str] = None,
        new_source: Optional[str] = None,
        existing_source: Optional[str] = None,
        new_title: Optional[str] = None,
        existing_title: Optional[str] = None,
    ):
        if chunk_a is None:
            chunk_a = {"text": existing_text or "", "url": existing_source, "title": existing_title}
        if chunk_b is None:
            chunk_b = {"text": new_text or "", "url": new_source, "title": new_title}
        super().__init__(chunk_a=chunk_a, chunk_b=chunk_b, similarity=similarity, conflict_type=conflict_type)

    @property
    def new_text(self) -> str:
        return (self.chunk_b or {}).get("text", "")

    @property
    def existing_text(self) -> str:
        return (self.chunk_a or {}).get("text", "")

    @property
    def new_source(self) -> Optional[str]:
        return (self.chunk_b or {}).get("url")

    @property
    def existing_source(self) -> Optional[str]:
        return (self.chunk_a or {}).get("url")

    @property
    def new_title(self) -> Optional[str]:
        return (self.chunk_b or {}).get("title")

    @property
    def existing_title(self) -> Optional[str]:
        return (self.chunk_a or {}).get("title")


class SmartDeduplicator(_CoreSmartDeduplicator):
    """Streaming-compatible SmartDeduplicator wrapper for ZEN_AI_RAG LocalRAG."""

    def __init__(self, *args, conflict_threshold: float = 0.75, **kwargs):
        model = kwargs.pop("model", None)
        super().__init__(*args, **kwargs)
        if model is not None:
            self._model = model
        self.conflict_threshold = conflict_threshold
        self._hash_cache: Set[str] = set()
        self._structural_cache: Set[str] = set()
        self._embedding_entries: List[Tuple[Any, str, Optional[str], Optional[str]]] = []
        self._stream_stats: Dict[str, int] = {
            "total_processed": 0,
            "kept": 0,
            "exact_duplicates": 0,
            "boilerplate": 0,
            "structural": 0,
            "semantic_duplicates": 0,
            "conflicts_detected": 0,
        }

    def clear(self) -> None:
        """Reset per-session streaming deduplication state."""
        self._hash_cache.clear()
        self._structural_cache.clear()
        self._embedding_entries.clear()
        for key in self._stream_stats:
            self._stream_stats[key] = 0

    def should_skip_chunk(
        self,
        text: str,
        embedding: Any = None,
        source_url: Optional[str] = None,
        title: Optional[str] = None,
    ) -> SimpleNamespace:
        """Evaluate one chunk incrementally against seen hashes, structure, and embeddings."""
        self._stream_stats["total_processed"] += 1
        cleaned = (text or "").strip()
        if _STRUCTURAL_NAV_RE.search(cleaned):
            self._stream_stats["structural"] += 1
            return SimpleNamespace(should_skip=True, reason="structural", conflict=None)
        if _EXTRA_BOILERPLATE_RE.search(cleaned) or any(p.search(cleaned) for p in _BOILERPLATE_PATTERNS):
            self._stream_stats["boilerplate"] += 1
            return SimpleNamespace(should_skip=True, reason="boilerplate", conflict=None)

        text_hash = hashlib.sha256(text.encode()).hexdigest()
        if text_hash in self._hash_cache:
            self._stream_stats["exact_duplicates"] += 1
            return SimpleNamespace(should_skip=True, reason="exact_duplicate", conflict=None)

        norm = self._normalize(cleaned)
        if norm and norm in self._structural_cache:
            self._stream_stats["structural"] += 1
            return SimpleNamespace(should_skip=True, reason="structural", conflict=None)

        conflict = None
        if embedding is not None and self._embedding_entries:
            try:
                import numpy as np

                vec = np.asarray(embedding, dtype=float)
                norm_v = float(np.linalg.norm(vec))
                if norm_v > 0:
                    vec = vec / norm_v
                    for prev_vec, prev_text, prev_url, prev_title in self._embedding_entries:
                        sim = float(np.dot(vec, prev_vec))
                        if sim >= self.semantic_threshold:
                            self._stream_stats["semantic_duplicates"] += 1
                            return SimpleNamespace(should_skip=True, reason="semantic", conflict=None)
                        if self.conflict_threshold <= sim < self.semantic_threshold and self._texts_conflict(cleaned, prev_text):
                            conflict = ConflictCandidate(
                                chunk_a={"text": prev_text, "url": prev_url, "title": prev_title},
                                chunk_b={"text": text, "url": source_url, "title": title},
                                similarity=sim,
                            )
                            self._stream_stats["conflicts_detected"] += 1
                            break
            except Exception:
                pass

        self._hash_cache.add(text_hash)
        if norm:
            self._structural_cache.add(norm)
        if embedding is not None:
            try:
                import numpy as np

                vec = np.asarray(embedding, dtype=float)
                norm_v = float(np.linalg.norm(vec))
                if norm_v > 0:
                    self._embedding_entries.append((vec / norm_v, cleaned, source_url, title))
            except Exception:
                pass
        self._stream_stats["kept"] += 1
        return SimpleNamespace(should_skip=False, reason=None, conflict=conflict)

    def get_stats(self) -> Dict[str, int]:
        """Return per-session streaming deduplication counters."""
        return dict(self._stream_stats)
