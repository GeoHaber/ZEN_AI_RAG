"""Red-first TDD tests for ZEN_AI_RAG bench Zena chat voice mode (Whisper STT + Supertonic TTS)."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "bench") not in sys.path:
    sys.path.insert(0, str(ROOT / "bench"))

import app as bench_app  # noqa: E402


def test_shared_ui_resolves_installed_zen_core_libs_ui():
    client = bench_app.app.test_client()
    r = client.get("/shared-ui/zen_chat.js")
    assert r.status_code == 200
    assert b"zen-transcribe" in r.data
    assert b"zen-speak" in r.data


def test_bench_voice_transcribe_and_speak_proxy_to_broker():
    client = bench_app.app.test_client()
    fake_broker = SimpleNamespace(_base="http://127.0.0.1:8800", _key="rag-key")
    seen = {}

    def fake_post(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        resp = MagicMock()
        resp.status_code = 200
        if "transcriptions" in url:
            resp.json.return_value = {"text": "Hola mundo", "language": "es"}
        else:
            resp.content = b"RIFF\x00\x00\x00\x00WAVE"
        return resp

    with patch("zen_core_libs.llm.client.connect", return_value=fake_broker), \
         patch("requests.post", side_effect=fake_post):
        r1 = client.post(
            "/api/voice/transcribe",
            data=b"WEBM",
            content_type="audio/webm",
        )
        assert r1.status_code == 200
        assert r1.get_json() == {"text": "Hola mundo", "language": "es"}
        assert "response_format=verbose_json" in seen["url"]
        assert seen["kwargs"]["headers"]["X-Audio-Language"] == "auto"

        r2 = client.post(
            "/api/voice/speak",
            json={"input": "Hola!", "language": "es"},
        )
        assert r2.status_code == 200
        assert r2.mimetype == "audio/wav"
        assert r2.data.startswith(b"RIFF")
        assert seen["kwargs"]["json"] == {"input": "Hola!", "language": "es"}


def test_bench_index_wires_zen_transcribe_and_zen_speak():
    html = (ROOT / "bench" / "templates" / "index.html").read_text(encoding="utf-8")
    assert "zen-transcribe" in html
    assert "/api/voice/transcribe" in html
    assert "zen-speak" in html
    assert "/api/voice/speak" in html
    assert "X-Audio-Language" in html
