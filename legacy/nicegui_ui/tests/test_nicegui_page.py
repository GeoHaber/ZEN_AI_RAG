"""The NiceGUI UI (zena.py) must register its real page and read only config it has.

2026-11-12 critic review: an X-Ray auto-fix had moved @ui.page("/") from nebula_page
onto a helper, so "/" rendered a half page (Settings / RAG buttons called handler
methods that do not exist) and nebula_page never ran. Moving it back alone would crash
every page load: ui/settings_dialog.py reads config.language / appearance / save(),
and ui/bootstrap.py reads config.zena_mode_enabled, none of which AppConfig had after
settings.SettingsManager was removed (c61717af).
"""

import ast
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Modules that do `from config_system import config` and run under the NiceGUI page.
NICEGUI_MODULES = ["zena.py", "ui/settings_dialog.py", "ui/bootstrap.py", "ui/background.py",
                   "ui/handlers.py", "ui/layout.py", "ui/actions.py", "ui/sidebar.py"]


def _page_functions(tree):
    out = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.decorator_list:
                if isinstance(d, ast.Call) and ast.unparse(d.func) == "ui.page":
                    out.append((ast.literal_eval(d.args[0]), n.name))
    return out


def test_root_page_is_nebula_page():
    tree = ast.parse((ROOT / "zena.py").read_text(encoding="utf-8"))
    assert _page_functions(tree) == [("/", "nebula_page")]


def _config_attr_chains(src):
    """config.<a> and config.<a>.<b> reads in a module (module-level `config` only)."""
    return set(re.findall(r"(?<![\w.])config\.([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?", src))


@pytest.mark.parametrize("rel", NICEGUI_MODULES)
def test_nicegui_modules_read_only_config_that_exists(rel):
    from config_system import AppConfig

    path = ROOT / rel
    if not path.exists():
        pytest.skip(f"{rel} not present")
    cfg = AppConfig()
    missing = []
    for attr, sub in sorted(_config_attr_chains(path.read_text(encoding="utf-8"))):
        if not hasattr(cfg, attr):
            missing.append(attr)
        elif sub and not callable(getattr(cfg, attr)) and not hasattr(getattr(cfg, attr), sub):
            missing.append(f"{attr}.{sub}")
    assert missing == [], f"{rel} reads config attributes AppConfig does not have"


def test_prefs_round_trip_and_keep_other_keys(tmp_path):
    from config_system import AppConfig

    path = tmp_path / "user_settings.json"
    path.write_text(json.dumps({"onboarded": True, "language": "he"}), encoding="utf-8")
    cfg = AppConfig().load_user_prefs(path)
    assert cfg.language.ui_language == "he"  # the Flet UI's top-level key is honoured

    cfg.appearance.font_size = "large"
    cfg.external_llm.anthropic_api_key = "sk-secret"
    assert cfg.save(path) is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["onboarded"] is True and data["language"] == "he"
    assert "sk-secret" not in path.read_text(encoding="utf-8"), "API keys must never be written"

    again = AppConfig().load_user_prefs(path)
    assert again.appearance.font_size == "large"
    again.reset()
    assert again.appearance.font_size == "medium"


def test_corrupt_settings_file_keeps_defaults(tmp_path):
    from config_system import AppConfig

    path = tmp_path / "user_settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert AppConfig().load_user_prefs(path).language.ui_language == "en"


def test_prefs_never_leak_into_config_json(tmp_path):
    from config_system import AppConfig

    out = tmp_path / "config.json"
    AppConfig().to_json(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "language" not in data and "external_llm" not in data


def test_zena_mode_block_is_read_from_config_json(tmp_path):
    from config_system import AppConfig

    p = tmp_path / "config.json"
    p.write_text(json.dumps({"zena_mode": {"enabled": True, "telegram_token": ""}}), encoding="utf-8")
    cfg = AppConfig.from_json(p)
    assert cfg.zena_mode_enabled is True
    assert cfg.get("zena_mode", {})["telegram_token"] == ""
    assert cfg.get_mgmt_url("/startup/progress") == f"http://{cfg.host}:{cfg.mgmt_port}/startup/progress"
    assert AppConfig().zena_mode_enabled is False


def test_importing_the_ui_in_tests_never_spawns_the_backend(monkeypatch):
    """config.system.auto_start_backend is True, so zena.py's import-time setup would
    Popen a real zena_mode.server; conftest sets ZENA_NO_BACKEND_AUTOSTART for tests."""
    import os

    background = pytest.importorskip("ui.background")
    assert os.environ.get("ZENA_NO_BACKEND_AUTOSTART") == "1"
    started = []
    monkeypatch.setattr(background.threading, "Thread", lambda *a, **kw: started.append(kw) or _NoThread())
    background.start_background_gateways()
    assert not any(kw.get("name") == "BackendLauncher" for kw in started)

    monkeypatch.delenv("ZENA_NO_BACKEND_AUTOSTART")
    background.start_background_gateways()
    assert any(kw.get("name") == "BackendLauncher" for kw in started)  # the guard is what stopped it


class _NoThread:
    def start(self):
        pass


def test_missing_gateway_packages_do_not_block_the_ui_import():
    """python-telegram-bot is optional: ui.background imports the gateways lazily."""
    src = (ROOT / "ui" / "background.py").read_text(encoding="utf-8")
    top_level = [n for n in ast.parse(src).body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not any("gateway_" in (getattr(n, "module", "") or "") for n in top_level)
