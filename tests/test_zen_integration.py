#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
test_zen_integration.py - Verify Phase 5 Integration
Tests that LocalLLMManager is properly integrated into ZenBrain.

Until 2026-11-12 every check caught its own exception and returned False, so under
pytest none of them could fail (a returned False is ignored). They now assert;
main() still prints a PASS/FAIL table when the file is run directly.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def test_zen_brain_imports():
    """ZenBrain imports, and finds local_llm (shipped in dist_build/_staging)."""
    from zena_mode import heart_and_brain

    assert heart_and_brain.ZenBrain is not None
    assert heart_and_brain.LocalLLMManager is not None, "local_llm not importable"
    assert heart_and_brain.zen_brain.manager is not None


def test_zen_brain_initialization():
    from zena_mode.heart_and_brain import ZenBrain
    from config_system import config

    brain = ZenBrain(Path(config.MODEL_DIR))
    assert brain.manager is not None and brain.status is None


def test_zen_brain_wake_up():
    """wake_up discovers models (read-only: it starts no process)."""
    from zena_mode.heart_and_brain import ZenBrain
    from config_system import config

    status = ZenBrain(Path(config.MODEL_DIR)).wake_up()
    assert status is not None
    assert status.models_discovered == len(status.models)


def test_zen_brain_recommendation():
    from zena_mode.heart_and_brain import ZenBrain
    from config_system import config

    brain = ZenBrain(Path(config.MODEL_DIR))
    brain.wake_up()
    recommended = brain.recommend_model()
    names = {m.filename for m in brain.status.models}
    assert (recommended in names) if names else recommended is None


def test_zen_brain_without_local_llm_disables_instead_of_crashing(monkeypatch):
    """Import-time singleton: a missing local_llm must disable LLM management, not raise TypeError."""
    import pytest
    from zena_mode import heart_and_brain

    monkeypatch.setattr(heart_and_brain, "LocalLLMManager", None)
    brain = heart_and_brain.ZenBrain()
    assert brain.manager is None
    with pytest.raises(RuntimeError, match="local_llm"):
        brain.wake_up()


def test_no_dead_code():
    """Dead code removed in Phase 5 stays removed."""
    assert not (PROJECT_ROOT / "zena_mode" / "voice_engine.py").exists()
    assert not (PROJECT_ROOT / "experimental_voice_lab").exists()


def main():
    """Run the checks outside pytest and print a summary."""
    tests = [
        ("Imports", test_zen_brain_imports),
        ("Initialization", test_zen_brain_initialization),
        ("Wake Up", test_zen_brain_wake_up),
        ("Recommendation", test_zen_brain_recommendation),
        ("Dead Code Cleanup", test_no_dead_code),
    ]
    results = []
    for name, test_func in tests:
        try:
            test_func()
            results.append((name, True))
        except Exception as e:  # noqa: BLE001 - report every failure kind
            print(f"✗ {name}: {type(e).__name__}: {e}")
            results.append((name, False))
    for name, ok in results:
        print(f"{'✓ PASS' if ok else '✗ FAIL'}: {name}")
    passed = sum(ok for _, ok in results)
    print(f"Score: {passed}/{len(results)}")
    return passed == len(results)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
