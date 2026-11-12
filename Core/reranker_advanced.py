"""Thin wrapper — canonical implementation lives in zen_core_libs.rag.reranker_advanced."""
from typing import Any, Dict, List, Optional

from zen_core_libs.rag.reranker_advanced import *  # noqa: F401,F403
from zen_core_libs.rag.reranker_advanced import AdvancedReranker as _CoreAdvancedReranker


class AdvancedReranker(_CoreAdvancedReranker):
    """ZEN_AI_RAG AdvancedReranker with writable model, legacy credibility/pattern aliases, and weights."""

    SOURCE_CREDIBILITY: Dict[str, float] = {
        **_CoreAdvancedReranker.SOURCE_CREDIBILITY,
        "official": 0.90,
        "academic": 0.92,
        "gov": 0.93,
        "wikipedia": 0.85,
        "forum": 0.45,
        "reddit": 0.40,
        "blog": 0.40,
    }

    QUERY_TYPE_PATTERNS = {
        **_CoreAdvancedReranker.ANSWER_TYPE_PATTERNS,
        "procedure": _CoreAdvancedReranker.ANSWER_TYPE_PATTERNS["process"],
        "temporal": _CoreAdvancedReranker.ANSWER_TYPE_PATTERNS["date"],
        "quantitative": _CoreAdvancedReranker.ANSWER_TYPE_PATTERNS["number"],
        "causal": _CoreAdvancedReranker.ANSWER_TYPE_PATTERNS["reason"],
    }

    @property
    def model(self):
        return super().model

    @model.setter
    def model(self, value: Any) -> None:
        self._model = value

    def rerank(
        self,
        query: str,
        chunks: List[Dict[str, Any]],
        top_k: int = 10,
        weights: Optional[Dict[str, float]] = None,
    ) -> List[Dict[str, Any]]:
        """Used by: enhanced_rag_service.EnhancedRAGService._execute_pipeline,
        rag_pipeline.LocalRAG.rerank.
        """
        if not weights:
            return super().rerank(query, chunks, top_k=top_k)
        orig = (self.W_SEMANTIC, self.W_POSITION, self.W_DENSITY, self.W_ANSWER_TYPE, self.W_SOURCE)
        try:
            self.W_SEMANTIC = weights.get("semantic", self.W_SEMANTIC)
            self.W_POSITION = weights.get("position", self.W_POSITION)
            self.W_DENSITY = weights.get("density", self.W_DENSITY)
            self.W_ANSWER_TYPE = weights.get("answer_type", self.W_ANSWER_TYPE)
            self.W_SOURCE = weights.get("source", self.W_SOURCE)
            return super().rerank(query, chunks, top_k=top_k)
        finally:
            self.W_SEMANTIC, self.W_POSITION, self.W_DENSITY, self.W_ANSWER_TYPE, self.W_SOURCE = orig
