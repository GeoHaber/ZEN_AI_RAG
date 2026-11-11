"""Thin wrapper — canonical implementation lives in zen_core_libs.rag.corrective."""
from zen_core_libs.rag.corrective import *  # noqa: F401,F403
from zen_core_libs.rag.corrective import CorrectiveRAG as _CoreCorrectiveRAG


if not hasattr(_CoreCorrectiveRAG, "_decompose_query"):
    _CoreCorrectiveRAG._decompose_query = _CoreCorrectiveRAG._decompose

CorrectiveRAG = _CoreCorrectiveRAG
