"""Thin wrapper — canonical implementation lives in zen_core_libs.rag.query_router.

Backward-compatible helpers and aliases for names used in ZEN_AI_RAG.
"""
import re
from zen_core_libs.rag.query_router import *  # noqa: F401,F403
from zen_core_libs.rag.query_router import (
    QueryIntent,
    QueryRouter as _BaseQueryRouter,
    RoutingResult,
    _INTENT_CONFIGS,
)

# Attach backward-compatible properties to RoutingResult so both
# zen_core_libs and legacy ZEN_AI_RAG callers share the exact same class.
if not hasattr(RoutingResult, "use_hyde"):
    RoutingResult.use_hyde = property(
        lambda self: (self.config or {}).get("retrieval") == "hyde"
    )
if not hasattr(RoutingResult, "use_flare"):
    RoutingResult.use_flare = property(
        lambda self: (self.config or {}).get("retrieval") == "flare"
    )

# Backward-compat alias used by existing ZEN_AI_RAG code
RoutingDecision = RoutingResult

_GREETING_RE = re.compile(
    r"^(hi|hello|hey|greetings|good\s+(morning|afternoon|evening)|thanks|thank\s+you)\b",
    re.IGNORECASE,
)


class QueryRouter(_BaseQueryRouter):
    """ZEN_AI_RAG QueryRouter with greeting/empty handling and static pipeline helper."""

    @staticmethod
    def get_pipeline_for_intent(intent: QueryIntent) -> dict:
        """Return pipeline configuration dict for *intent* with legacy keys."""
        cfg = dict(_INTENT_CONFIGS.get(intent, _INTENT_CONFIGS[QueryIntent.SIMPLE]))
        retrieval = cfg.get("retrieval", "basic")
        cfg.setdefault("pipeline", retrieval)
        cfg.setdefault("use_hyde", retrieval == "hyde")
        cfg.setdefault("use_flare", retrieval == "flare")
        return cfg

    def route(self, query: str) -> RoutingResult:
        """Classify *query*, routing empty strings and greetings to CONVERSATIONAL."""
        q = (query or "").strip()
        if not q or _GREETING_RE.match(q):
            return RoutingResult(
                intent=QueryIntent.CONVERSATIONAL,
                confidence=0.9,
                config=self.get_pipeline_for_intent(QueryIntent.CONVERSATIONAL),
            )
        return super().route(query)
