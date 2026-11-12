"""The suite never writes the operator's real state.

2026-11-11: a test_gorilla_monkey run rewrote data/user_settings.json (language "he" -> "es",
onboarded) through ui_flet.persistence.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REAL_SETTINGS = ROOT / "data" / "user_settings.json"


def test_settings_file_points_outside_the_repo():
    import ui_flet.persistence as persistence

    assert Path(persistence.SETTINGS_FILE).resolve() != REAL_SETTINGS.resolve()


def test_saving_settings_leaves_the_real_file_alone():
    import ui_flet.persistence as persistence

    before = REAL_SETTINGS.read_bytes() if REAL_SETTINGS.exists() else None
    persistence.save_settings({"language": "xx", "onboarded": True})
    persistence.flush_settings() if hasattr(persistence, "flush_settings") else None
    after = REAL_SETTINGS.read_bytes() if REAL_SETTINGS.exists() else None
    assert after == before
