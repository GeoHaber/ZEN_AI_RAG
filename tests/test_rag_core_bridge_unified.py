"""Complex integration tests for unified ZEN_AI_RAG LocalRAGv2 bridge."""

from __future__ import annotations

import asyncio

from zena_mode.rag_core_bridge import AsyncLocalRAGv2, LocalRAGv2, generate_rag_response


def test_complex_multi_doc_filtering_ontology_and_mutation(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_EMBED_BACKEND", "lexical")
    rag = LocalRAGv2(cache_dir=tmp_path, backend="hnsw")

    docs = [
        {
            "url": "kb/oet_catalyst.md",
            "title": "OET Thesis",
            "content": (
                "# Fleet Expansion\n\n"
                "Okeanis agreed to acquire two scrubber-fitted VLCC tankers with zero equity dilution."
            ),
            "metadata": {"ticker": "OET", "category": "catalyst"},
        },
        {
            "url": "kb/nvda_hw.md",
            "title": "NVDA Compute",
            "content": (
                "# AI Infrastructure\n\n"
                "Hyperscalers are racking liquid-cooled GB200 compute trays across Tier-1 clusters."
            ),
            "metadata": {"ticker": "NVDA", "category": "catalyst"},
        },
        {
            "url": "kb/nvda_form4.md",
            "title": "NVDA Insider",
            "content": (
                "# Regulatory Filing\n\n"
                "Officer disposed shares via pre-scheduled Form 4 / 10b5-1 trading program."
            ),
            "metadata": {"ticker": "NVDA", "category": "filing"},
        },
        {
            "url": "kb/noise_junk.md",
            "title": "Tiny",
            "content": "too short",  # Should be filtered by filter_junk=True (<15 chars)
        },
    ]
    # Add 25 distractors mentioning hardware, filings, shares
    for i in range(25):
        docs.append(
            {
                "url": f"kb/noise_{i}.md",
                "title": f"Noise {i}",
                "content": f"# Digest {i}\n\nWeekly equity shares recap mentioning racks, filings, and tanker rates #{i}.",
                "metadata": {"ticker": "NOISE", "category": "digest"},
            }
        )

    rag.build_index(docs, filter_junk=True)
    # 3 real docs + 25 noise docs; junk <15 chars excluded
    assert all(c["url"] != "kb/noise_junk.md" for c in rag.chunks)
    assert rag.ntotal >= 28

    # 1. Indirect ontology retrieval + normalized [0, 1] score passing 0.5 threshold
    hits = rag.hybrid_search("vessel acquisition", k=3)
    assert hits and hits[0]["url"] == "kb/oet_catalyst.md"
    assert 0.5 <= hits[0]["score"] <= 1.0

    # 2. Metadata + concept filter narrows NVDA results exclusively to filing
    insider_hits = rag.hybrid_search(
        "share transaction",
        k=5,
        metadata_filter={"ticker": "NVDA"},
        concept_filter="INSIDER_FILING",
    )
    assert len(insider_hits) == 1
    assert insider_hits[0]["url"] == "kb/nvda_form4.md"

    # 3. Incremental add_chunks persists cleanly and reloads in a new LocalRAGv2 instance
    added = rag.add_chunks(
        [
            {
                "text": "SQLite FTS5 uses porter unicode61 tokenization and atomic snapshot backup.",
                "url": "kb/eng_fts.md",
                "title": "Storage Engine",
                "section": "Inverted Index",
                "metadata": {"component": "sqlite"},
            }
        ]
    )
    assert added == 1

    fresh = LocalRAGv2(cache_dir=tmp_path, backend="hnsw")
    assert fresh.ntotal == rag.ntotal
    eng_hits = fresh.search("BM25 FTS5", k=2, domain_filter="engineering")
    assert eng_hits and eng_hits[0]["url"] == "kb/eng_fts.md"

    # 4. Rerank fallback orders matching chunk first while keeping score in [0, 1]
    reranked = fresh.rerank("SQLite porter tokenization", eng_hits + hits[:2], top_k=2)
    assert len(reranked) == 2
    assert reranked[0]["url"] == "kb/eng_fts.md"
    assert 0.0 <= reranked[0]["score"] <= 1.0

    # 5. Streaming RAG response helper formats context & yields LLM tokens
    class _FakeLLM:
        def stream_chat(self, prompt, system_prompt=None):
            assert "GB200" in prompt or "NVDA" in prompt
            yield "Verified: "
            yield "GB200 ramp."

    out = "".join(generate_rag_response("AI accelerator", fresh, _FakeLLM(), k=2))
    assert out == "Verified: GB200 ramp."

    rag.close()
    fresh.close()


async def test_async_local_rag_v2_concurrent_queries_and_rebuild(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_EMBED_BACKEND", "lexical")
    rag = AsyncLocalRAGv2(cache_dir=tmp_path, backend="turboquant")
    await rag.build_index_async(
        [
            {"url": "a.md", "title": "A", "content": "FastEmbed ONNX runs BAAI/bge-small-en-v1.5 locally."},
            {"url": "b.md", "title": "B", "content": "TurboQuant compresses vectors ~5.5x using polar quantization."},
            {"url": "c.md", "title": "C", "content": "Costco declared a special dividend and 10b-18 buyback."},
        ]
    )

    r1, r2, r3 = await asyncio.gather(
        rag.hybrid_search_async("ONNX embedding model", k=1),
        rag.search_async("vector index polar quantization", k=1),
        rag.hybrid_search_async("capital return", k=1),
    )
    assert r1[0]["url"] == "a.md"
    assert r2[0]["url"] == "b.md"
    assert r3[0]["url"] == "c.md"

    added = await rag.add_chunks_async([{"text": "Co-packaged optical interconnects save watts.", "url": "d.md", "title": "D"}])
    assert added == 1
    assert rag.ntotal == 4
    rag.close()
