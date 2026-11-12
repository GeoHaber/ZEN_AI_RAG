"""Every Flet control the UI builds uses arguments and handlers the installed flet accepts.

flet 0.80 (pinned in requirements.txt) renamed Dropdown.on_change to on_select:
passing on_change= raised TypeError (the Settings dialog could not open) and assigning
dd.on_change = f was silently ignored (language and RAG-mode pickers did nothing).
"""

import ast
import dataclasses
from pathlib import Path

import pytest

ft = pytest.importorskip("flet", reason="flet is pinned in requirements.txt; install it to check the UI wiring")

ROOT = Path(__file__).resolve().parent.parent
UI_FILES = sorted((ROOT / "ui_flet").glob("*.py")) + [ROOT / "zena_flet.py"]


def _control_class(call):
    """`ft.Dropdown(...)` -> flet.Dropdown, else None."""
    f = call.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "ft":
        return getattr(ft, f.attr, None)
    return None


def _fields(cls):
    try:
        return {f.name for f in dataclasses.fields(cls)}
    except TypeError:
        return None


def _wiring_problems(source: str, filename: str) -> list:
    tree = ast.parse(source)
    problems = []
    bound = {}  # variable name -> flet class it was built from (per module, last wins)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            cls = _control_class(node.value)
            if cls is not None:
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        bound[t.id] = cls
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            cls = _control_class(node)
            fields = _fields(cls) if cls else None
            if fields:
                for kw in node.keywords:  # flet 0.80 constructors are dataclasses: unknown kwargs raise
                    if kw.arg and kw.arg not in fields:
                        problems.append(f"{filename}:{node.lineno} ft.{cls.__name__}({kw.arg}=...) not a flet field")
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if (isinstance(t, ast.Attribute) and t.attr.startswith("on_")
                        and isinstance(t.value, ast.Name) and t.value.id in bound):
                    cls = bound[t.value.id]
                    fields = _fields(cls)
                    if fields and t.attr not in fields:
                        problems.append(f"{filename}:{node.lineno} {t.value.id}.{t.attr} = ... ignored by ft.{cls.__name__}")
    return problems


@pytest.mark.parametrize("path", UI_FILES, ids=lambda p: p.name)
def test_event_handlers_exist_in_installed_flet(path):
    assert _wiring_problems(path.read_text(encoding="utf-8"), path.name) == []


def test_checker_catches_the_dropdown_rename():
    bad = "import flet as ft\nd = ft.Dropdown(on_change=f)\ne = ft.Dropdown()\ne.on_change = f\n"
    problems = _wiring_problems(bad, "x.py")
    assert len(problems) == 2
