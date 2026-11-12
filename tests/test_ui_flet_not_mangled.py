"""Guard: ui_flet modules must not carry X-Ray v3 auto-fixer damage.

The old auto-fixer split long functions into ``_foo_part2`` helper chains and
lost locals/closures, which only fails at runtime with NameError. These checks
are static: compile, no ``_part<N>`` top-level helpers, no unresolved names.
"""

from __future__ import annotations

import ast
import builtins
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = [
    "settings_dialog",
    "voice_panel",
    "sidebar",
    "chat_panel",
    "model_panel",
    "onboarding",
    "dashboard_panel",
    "rag_panel",
]
_BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def _bound_names(tree: ast.AST) -> set[str]:
    """Every name bound anywhere in the module (imports, defs, assignments, args, ...)."""
    names: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            names.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                names.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
    return names


def unresolved_names(src: str) -> list[tuple[str, int]]:
    """Scope-aware: a Load must resolve in its own function, an enclosing one, or module scope."""
    tree = ast.parse(src)
    problems: list[tuple[str, int]] = []

    def scope_bindings(fn) -> set[str]:
        """Names bound directly in this function (not in nested functions)."""
        out: set[str] = set()
        a = fn.args
        for x in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
            if x:
                out.add(x.arg)
        stack = list(fn.body) if not isinstance(fn, ast.Lambda) else [fn.body]
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(n.name)
                continue  # its body is a separate scope
            if isinstance(n, ast.Lambda):
                continue
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                out.add(n.id)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for al in n.names:
                    out.add((al.asname or al.name).split(".")[0])
            elif isinstance(n, ast.ExceptHandler) and n.name:
                out.add(n.name)
            stack.extend(ast.iter_child_nodes(n))
        return out

    module_names = set()
    for n in tree.body:
        module_names |= _bound_names(n) if not isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) else {n.name}

    def visit(node, enclosing: set[str]):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                # decorators/defaults evaluate in the outer scope
                outer = list(getattr(child, "decorator_list", [])) + child.args.defaults
                outer += [d for d in child.args.kw_defaults if d]
                for o in outer:
                    visit_expr(o, enclosing)
                inner = enclosing | scope_bindings(child)
                body = child.body if isinstance(child.body, list) else [child.body]
                for b in body:
                    visit_expr(b, inner)
            elif isinstance(child, ast.ClassDef):
                visit(child, enclosing)
            else:
                check(child, enclosing)
                visit(child, enclosing)

    def visit_expr(node, enclosing: set[str]):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            wrapper = ast.Module(body=[node], type_ignores=[])
            visit(wrapper, enclosing)
            return
        check(node, enclosing)
        visit(node, enclosing)

    def check(n, enclosing: set[str]):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            if n.id not in enclosing and n.id not in module_names and n.id not in _BUILTINS:
                problems.append((n.id, n.lineno))

    visit(tree, set())
    return problems


def _check_source(src: str) -> list[str]:
    errs: list[str] = []
    try:
        tree = ast.parse(src)
        compile(src, "<ui_flet>", "exec")
    except SyntaxError as exc:
        return [f"syntax error: {exc}"]
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.search(r"_part\d", n.name):
            errs.append(f"auto-fixer helper left behind: {n.name}")
    errs += [f"unresolved name {name!r} at line {ln}" for name, ln in unresolved_names(src)]
    return errs


@pytest.mark.parametrize("mod", FILES)
def test_ui_flet_module_not_mangled(mod):
    src = (ROOT / "ui_flet" / f"{mod}.py").read_text(encoding="utf-8")
    assert _check_source(src) == []


def test_checker_catches_the_mangling_shape():
    """The checker itself must flag the auto-fixer's signature (so a green run means something)."""
    mangled = (
        "def _show_part2(x):\n"
        "    page.update()\n"
        "def show(page):\n"
        "    return _show_part2(1)\n"
    )
    errs = _check_source(mangled)
    assert any("_show_part2" in e for e in errs)
    assert any("'page'" in e for e in errs)
    ok = "def show(page):\n    def inner():\n        page.update()\n    inner()\n"
    assert _check_source(ok) == []

