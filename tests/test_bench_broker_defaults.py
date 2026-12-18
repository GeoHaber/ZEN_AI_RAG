"""Tests for ZEN_AI_RAG/bench/app.py zen_llm_broker (:8800) defaults and registration."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock


def _load_bench_app(monkeypatch, tmp_path):
    bench_dir = Path(__file__).resolve().parents[1] / "bench"
    monkeypatch.syspath_prepend(str(bench_dir))
    monkeypatch.chdir(tmp_path)
    for var in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)

    # Clear cached module if previously loaded in the test session
    sys.modules.pop("zen_ai_rag_bench_app", None)
    spec = importlib.util.spec_from_file_location("zen_ai_rag_bench_app", bench_dir / "app.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["zen_ai_rag_bench_app"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_bench_defaults_point_to_zen_llm_broker(monkeypatch, tmp_path):
    mod = _load_bench_app(monkeypatch, tmp_path)
    assert mod.LLM_BASE_URL == "http://127.0.0.1:8800/v1"
    assert mod.LLM_MODEL == "general"
    assert mod.LLM_API_KEY == ""


def test_resolve_broker_api_key_registers_and_caches(monkeypatch, tmp_path):
    mod = _load_bench_app(monkeypatch, tmp_path)
    mod._BROKER_KEYS_BY_ORIGIN.clear()

    fake_resp = MagicMock()
    fake_resp.ok = True
    fake_resp.json.return_value = {"key": "zk-test-1234"}
    post_mock = MagicMock(return_value=fake_resp)
    monkeypatch.setattr(mod.http_requests, "post", post_mock)

    settings_1 = mod._get_llm_settings()
    settings_2 = mod._get_llm_settings()

    assert settings_1["base_url"] == "http://127.0.0.1:8800/v1"
    assert settings_1["api_key"] == "zk-test-1234"
    assert settings_2["api_key"] == "zk-test-1234"
    assert post_mock.call_count == 1
    assert post_mock.call_args[0][0] == "http://127.0.0.1:8800/zen/register"
    assert post_mock.call_args[1]["json"] == {"app": "zen_ai_rag_bench"}


def test_resolve_broker_api_key_preserves_explicit_key(monkeypatch, tmp_path):
    mod = _load_bench_app(monkeypatch, tmp_path)
    post_mock = MagicMock()
    monkeypatch.setattr(mod.http_requests, "post", post_mock)

    assert mod._resolve_broker_api_key("http://127.0.0.1:8800/v1", "zk-explicit") == "zk-explicit"
    assert mod._resolve_broker_api_key("http://127.0.0.1:9999/v1", "") == ""
    assert post_mock.call_count == 0


def test_contextual_compressor_delegates_to_zen_core_libs():
    from Core.contextual_compressor import ContextualCompressor as CoreCC
    from zen_core_libs.rag.contextual_compressor import ContextualCompressor as LibCC

    assert CoreCC is LibCC


def test_api_rag_diagnose_endpoint(monkeypatch, tmp_path):
    mod = _load_bench_app(monkeypatch, tmp_path)
    client = mod.app.test_client()

    bad = client.post(
        "/api/rag/diagnose",
        json={
            "query": "What is gross margin?",
            "answer": "Margin was 30% [2].",
            "chunks": ["Revenue 480 million, COGS 360 million."],
            "scores": [0.9],
        },
    )
    assert bad.status_code == 200
    payload = bad.get_json()
    assert payload["healthy"] is False
    assert "hallucinated_citation" in payload["codes"]
    assert "unsupported_number" in payload["codes"]
    assert payload["invalid_citations"] == [2]
    assert payload["ungrounded_numbers"] == ["30%"]

    good = client.post(
        "/api/rag/diagnose",
        json={
            "query": "What is revenue?",
            "answer": "Revenue was 480 million [1].",
            "chunks": ["Revenue 480 million."],
            "scores": [0.9],
        },
    )
    assert good.status_code == 200
    assert good.get_json()["healthy"] is True
    assert good.get_json()["codes"] == ["healthy"]
