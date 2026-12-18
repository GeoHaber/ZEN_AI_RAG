"""Core/contextual_compressor.py — Delegates to zen_core_libs.rag.ContextualCompressor.

Kept as a thin re-export wrapper so existing imports from
``Core.contextual_compressor`` share the single SSOT implementation in
``zen_core_libs.rag.contextual_compressor``.
"""

from __future__ import annotations

from zen_core_libs.rag.contextual_compressor import ContextualCompressor

_instance: ContextualCompressor | None = None


def get_contextual_compressor(llm_backend=None) -> ContextualCompressor:
    """Get or create global contextual compressor instance."""
    global _instance
    if _instance is None:
        _instance = ContextualCompressor(llm_backend=llm_backend)
    return _instance


__all__ = ["ContextualCompressor", "get_contextual_compressor"]
