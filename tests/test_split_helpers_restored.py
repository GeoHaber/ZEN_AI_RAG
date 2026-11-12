"""Files the X-Ray v3 auto-fixer split apart stay whole.

The fixer moved methods into module-level `_x_partN(self)` helpers, so classes silently
lost them (VoiceManager.transcribe, DirectoryScanner.scan, ...), and in rag_panel.py it put
`await` in a sync helper so the module did not compile. Restored 2026-11-11.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# file -> {class: methods that must be defined on it}
RESTORED = {
    "zena_mode/voice_manager.py": {"VoiceManager": ["transcribe", "synthesize", "get_status", "record_audio"]},
    "zena_mode/directory_scanner.py": {"DirectoryScanner": ["scan", "get_stats", "check_project_dependencies"]},
    "zena_mode/microphone_healer.py": {"MicrophoneHealer": ["full_diagnostic", "auto_heal"]},
    "zena_mode/voice_manager_with_healing.py": {"VoiceManagerWithHealing": ["record_audio_with_healing", "get_health_report"]},
    "scripts/intelligent_router.py": {"IntelligentRouter": ["route", "get_stats", "export_history", "print_performance_report"]},
    "scripts/cleanup_policy.py": {"UploadCleanupPolicy": ["cleanup", "get_stats"]},
    "tests/test_rag_precision.py": {"TestRAGPrecision": ["test_hallucination_verification_mixed", "test_hallucination_verification_perfect"]},
    "tests/test_real_world_sites.py": {},
    "ui_flet/rag_panel.py": {},
}


def _check(source: str, classes: dict) -> list:
    """Problems in one file's source; empty when whole."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"does not compile: {exc}"]
    problems = [f"split helper {n.name}()" for n in tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and "_part" in n.name]
    for cls_name, methods in classes.items():
        defined = {m.name for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and c.name == cls_name
                   for m in c.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
        problems += [f"{cls_name}.{m} missing" for m in methods if m not in defined]
    for fn in ast.walk(tree):  # await only inside async def
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                if isinstance(node, ast.Await) and not any(
                    isinstance(inner, ast.AsyncFunctionDef) and node in ast.walk(inner) for inner in ast.walk(fn)
                ):
                    problems.append(f"await inside sync {fn.name}()")
                    break
    return problems


@pytest.mark.parametrize("rel", sorted(RESTORED))
def test_file_is_whole(rel):
    assert _check((ROOT / rel).read_text(encoding="utf-8"), RESTORED[rel]) == []


def test_check_catches_the_original_damage():
    """The checker itself: a helper holding a method, a missing method, and await in a sync def."""
    mangled = (
        "class VoiceManager:\n    def a(self):\n        pass\n\n"
        "def _record_audio_part1(self):\n    def transcribe(self):\n        pass\n\n"
        "def _scan_part2():\n    await x()\n"
    )
    problems = _check(mangled, {"VoiceManager": ["transcribe"]})
    assert any("split helper" in p for p in problems)
    assert "VoiceManager.transcribe missing" in problems
    assert any("await inside sync" in p for p in problems)


def test_voice_manager_methods_are_callable():
    from zena_mode.voice_manager import VoiceManager

    for name in ("transcribe", "synthesize", "get_status", "record_audio"):
        assert callable(getattr(VoiceManager, name, None)), name
