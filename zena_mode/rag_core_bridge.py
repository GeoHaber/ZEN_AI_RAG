"""
rag_core_bridge.py — Unified ZEN_AI_RAG bridge backed by ``zen_core_libs.rag.RAGIndex``.

Replaces legacy Qdrant/rag_core adapters with the unified GeoHab engine:
  - SQLite FTS5 (``porter unicode61``) BM25 full-text + metadata store
  - Dense embeddings via FastEmbed ONNX (with SentenceTransformer / hashed lexical fallback)
  - HNSW (``hnswlib``) / TurboQuant pluggable vector index
  - Structure-aware Markdown contextual chunking + normalized SHA-256 dedup
  - SQLite Ontology concept/alias/inheritance resolution & RRF fusion
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from zen_core_libs.rag.rag_index import Chunk, RAGIndex, chunk_text, warmup as _warmup_rag

logger = logging.getLogger(__name__)


def _default_cache_dir() -> Path:
    """Used by: LocalRAGv2.__init__."""
    try:
        from config_system import config

        return Path(config.BASE_DIR) / "rag_cache"
    except Exception:
        return Path("./rag_cache")


def _normalize_score(score: float, *, mode: str) -> float:
    """Normalize RRF (~0.008–0.020) and cosine/rerank scores into [0.0, 1.0]."""
    val = float(score or 0.0)
    if val <= 0.0:
        return 0.0
    if mode == "hybrid" and val <= 0.1:
        # 1 / (60 + 1) ≈ 0.01639 is the single-rank-0 ceiling without ontology boost.
        return min(1.0, max(0.0, val * 61.0))
    return min(1.0, max(0.0, val))


def _token_overlap_score(query: str, text: str) -> float:
    """Used by: LocalRAGv2.rerank."""
    q_terms = {t for t in query.lower().split() if len(t) >= 2}
    if not q_terms:
        return 0.0
    t_lower = text.lower()
    hits = sum(1 for t in q_terms if t in t_lower)
    return hits / len(q_terms)


class LocalRAGv2:
    """ZEN_AI_RAG local retrieval engine powered by unified ``zen_core_libs.rag.RAGIndex``."""

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        *,
        backend: Optional[str] = None,
        enable_ontology: bool = True,
        ontology_pack: Optional[str] = "all",
        allow_lexical_fallback: bool = True,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.qdrant = None  # Legacy attribute retained for compatibility; SQLite+HNSW is embedded.
        self._index = RAGIndex(
            backend=backend,
            allow_lexical_fallback=allow_lexical_fallback,
            enable_ontology=enable_ontology,
            ontology_pack=ontology_pack,
        )
        self._index.SAVE_DIR = self.cache_dir
        self._documents_meta: List[Dict[str, Any]] = []
        self.load(self.cache_dir)

    @property
    def chunks(self) -> List[Dict[str, Any]]:
        """Return lightweight dict views of currently indexed chunks."""
        return [
            {
                "text": c.text,
                "url": c.source_url,
                "source": c.source_url,
                "title": c.page_title,
                "section": c.section,
                "chunk_index": c.chunk_idx,
                "metadata": c.metadata or {},
            }
            for c in self._index.chunks
        ]

    @property
    def ntotal(self) -> int:
        """Total indexed chunks."""
        return self._index.n_chunks

    def warmup(self) -> None:
        """Pre-load embedding model weights into memory."""
        try:
            _warmup_rag()
        except Exception as exc:
            logger.debug("RAG warmup skipped: %s", exc)

    def chunk_documents(
        self,
        documents: List[Dict[str, Any]],
        chunk_size: int = 512,
        overlap: int = 64,
        filter_junk: bool = True,
    ) -> List[Dict[str, Any]]:
        """Split raw documents using contextual Markdown-hierarchy chunking."""
        out: List[Dict[str, Any]] = []
        for doc in documents or []:
            content = str(doc.get("content") or doc.get("text") or "").strip()
            if not content:
                continue
            url = str(doc.get("url") or doc.get("source") or "unknown")
            title = str(doc.get("title") or url)
            meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else None
            pieces = chunk_text(
                content,
                source_url=url,
                page_title=title,
                chunk_size=chunk_size,
                overlap=overlap,
                metadata=meta,
            )
            for c in pieces:
                if filter_junk and len(c.text.strip()) < 15:
                    continue
                out.append(
                    {
                        "text": c.text,
                        "url": c.source_url,
                        "source": c.source_url,
                        "title": c.page_title,
                        "section": c.section,
                        "context_prefix": c.context_prefix,
                        "chunk_index": c.chunk_idx,
                        "char_offset": c.char_offset,
                        "metadata": c.metadata or {},
                    }
                )
        return out

    def build_index(
        self,
        documents: List[Dict[str, Any]],
        dedup_threshold: Optional[float] = None,  # noqa: ARG002
        filter_junk: bool = True,
    ) -> None:
        """Rebuild the unified SQLite FTS5 + HNSW/TurboQuant + Ontology index."""
        self._index.clear()
        self._documents_meta = list(documents or [])
        chunk_dicts = self.chunk_documents(self._documents_meta, filter_junk=filter_junk)
        if chunk_dicts:
            self.add_chunks(chunk_dicts)
        else:
            self.save(self.cache_dir)

    def add_chunks(
        self,
        chunks: List[Dict[str, Any]],
        dedup_threshold: Optional[float] = None,  # noqa: ARG002
    ) -> int:
        """Add pre-chunked dicts to the unified index and persist atomically."""
        built: List[Chunk] = []
        for i, item in enumerate(chunks or []):
            text = str(item.get("text") or item.get("content") or "").strip()
            if not text:
                continue
            url = str(item.get("url") or item.get("source") or "unknown")
            title = str(item.get("title") or url)
            built.append(
                Chunk(
                    text=text,
                    source_url=url,
                    page_title=title,
                    chunk_idx=int(item.get("chunk_index", item.get("chunk_idx", i))),
                    char_offset=int(item.get("char_offset", 0)),
                    section=str(item.get("section") or ""),
                    context_prefix=str(item.get("context_prefix") or ""),
                    metadata=item.get("metadata") if isinstance(item.get("metadata"), dict) else None,
                )
            )
        if not built:
            return 0
        added = self._index.add_chunks(built)
        self.save(self.cache_dir)
        return added

    def _format_results(self, results: List[Any], *, mode: str) -> List[Dict[str, Any]]:
        """Used by: LocalRAGv2.hybrid_search, LocalRAGv2.search."""
        formatted: List[Dict[str, Any]] = []
        for r in results:
            norm = _normalize_score(r.score, mode=mode)
            c = r.chunk
            formatted.append(
                {
                    "text": c.text,
                    "url": c.source_url,
                    "source": c.source_url,
                    "title": c.page_title,
                    "section": c.section,
                    "chunk_index": c.chunk_idx,
                    "score": round(norm, 4),
                    "fusion_score": round(norm, 4),
                    "raw_score": float(r.score),
                    "metadata": c.metadata or {},
                }
            )
        return formatted

    def search(
        self,
        query: str,
        k: int = 5,
        rerank: bool = False,
        *,
        mode: str = "hybrid",
        source_filter: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
        concept_filter: Optional[str] = None,
        domain_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Run unified search (hybrid FTS5+HNSW+Ontology by default)."""
        hits = self._index.search(
            query,
            k=k,
            mode=mode,
            rerank=rerank,
            source_filter=source_filter,
            metadata_filter=metadata_filter,
            concept_filter=concept_filter,
            domain_filter=domain_filter,
        )
        return self._format_results(hits, mode=mode)

    def hybrid_search(
        self,
        query: str,
        k: int = 5,
        alpha: float = 0.55,
        rerank: bool = False,
        *,
        source_filter: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
        concept_filter: Optional[str] = None,
        domain_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Explicit hybrid dense + SQLite FTS5 + Ontology search returning [0, 1] scores."""
        hits = self._index.hybrid_search(
            query,
            k=k,
            alpha=alpha,
            rerank=rerank,
            source_filter=source_filter,
            metadata_filter=metadata_filter,
            concept_filter=concept_filter,
            domain_filter=domain_filter,
        )
        return self._format_results(hits, mode="hybrid")

    def rerank(self, query: str, chunks: List[Dict[str, Any]], top_k: int = 5) -> List[Dict[str, Any]]:
        """Rerank a candidate list using FastEmbed ONNX reranker with lexical fallback."""
        if not chunks:
            return []
        try:
            from zen_core_libs.rag.fastembed_adapter import FastEmbedReranker

            reranker = FastEmbedReranker()
            texts = [str(c.get("text") or "") for c in chunks]
            scored = reranker.rerank(query, texts, top_k=top_k)
            if scored:
                out = []
                for idx, score in scored:
                    item = dict(chunks[idx])
                    item["rerank_score"] = float(score)
                    item["score"] = min(1.0, max(0.0, float(score)))
                    out.append(item)
                return out
        except Exception as exc:
            logger.debug("FastEmbedReranker fallback to lexical overlap: %s", exc)

        ranked = sorted(
            chunks,
            key=lambda c: (float(c.get("score", 0.0)) + _token_overlap_score(query, str(c.get("text") or ""))) * 0.5,
            reverse=True,
        )
        return ranked[:top_k]

    def save(self, path: Optional[Path] = None) -> None:
        """Persist index atomically to SQLite + HNSW + numpy files."""
        target = Path(path) if path else self.cache_dir
        self._index.save(target)

    def load(self, path: Optional[Path] = None) -> bool:
        """Load persisted index if compatible; return True if chunks loaded."""
        target = Path(path) if path else self.cache_dir
        if not (target / "embedding_model.json").exists() and not (target / "rag_index.db").exists():
            return False
        self._index.load(target)
        return self._index.n_chunks > 0

    def get_stats(self) -> Dict[str, Any]:
        """Return unified backend, FTS5, HNSW/TurboQuant, and ontology metrics."""
        stats = dict(self._index.stats)
        stats["total_chunks"] = stats.get("n_chunks", 0)
        stats["engine"] = "zen_core_libs.RAGIndex"
        stats["cache_dir"] = str(self.cache_dir)
        return stats

    def close(self) -> None:
        """Release SQLite resources cleanly."""
        if self._index._fts is not None:
            self._index._fts.close()

    def __del__(self):
        """Called dynamically: by name, through a table, or by a framework."""
        try:
            self.close()
        except Exception:
            pass


class AsyncLocalRAGv2(LocalRAGv2):
    """Async wrapper delegating blocking index calls to worker threads."""

    async def search_async(self, query: str, k: int = 5, **kwargs: Any) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.search, query, k, **kwargs)

    async def hybrid_search_async(
        self, query: str, k: int = 5, alpha: float = 0.55, **kwargs: Any
    ) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.hybrid_search, query, k, alpha, **kwargs)

    async def rerank_async(self, query: str, chunks: List[Dict[str, Any]], top_k: int = 5) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.rerank, query, chunks, top_k)

    async def build_index_async(
        self, documents: List[Dict[str, Any]], dedup_threshold: Optional[float] = None
    ) -> None:
        await asyncio.to_thread(self.build_index, documents, dedup_threshold)

    async def add_chunks_async(
        self, chunks: List[Dict[str, Any]], dedup_threshold: Optional[float] = None
    ) -> int:
        return await asyncio.to_thread(self.add_chunks, chunks, dedup_threshold)


def generate_rag_response(
    query: str,
    rag: LocalRAGv2,
    llm_backend: Any,
    k: int = 5,
    system_prompt: Optional[str] = None,
) -> Generator[str, None, None]:
    """Retrieve hybrid context via ``LocalRAGv2`` and stream LLM response tokens."""
    hits = rag.hybrid_search(query, k=k)
    context_blocks = [
        f"[{i + 1}] ({h.get('title', 'doc')} | score={h.get('score', 0):.2f})\n{h.get('text', '')}"
        for i, h in enumerate(hits)
    ]
    context = "\n\n".join(context_blocks)
    prompt = f"Context:\n{context}\n\nQuestion: {query}" if context else query
    if hasattr(llm_backend, "stream_chat"):
        yield from llm_backend.stream_chat(prompt, system_prompt=system_prompt)
    elif hasattr(llm_backend, "generate"):
        yield str(llm_backend.generate(prompt))
    elif callable(llm_backend):
        yield str(llm_backend(prompt))
