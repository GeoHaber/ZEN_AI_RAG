"""Guard: the X-Ray v3 auto-fixer split functions into `_foo_part2` helper chains
and dropped names (self, constants, imports). These files must stay whole:
no top-level `_part<N>` helpers and no loads of names that nothing defines."""
import ast
import os
import builtins
import symtable
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("ZEN_MANGLE_ROOT") or Path(__file__).resolve().parent.parent)
FILES = [
    "zena.py",
    "zena_mode/arbitrage.py",
    "zena_mode/production_microphone_healer.py",
    "zena_mode/resource_manager.py",
    "ui/modern_ui_demo.py",
    "ui_components/__init__.py",
]
_MODULE_DUNDERS = {"__file__", "__name__", "__doc__", "__spec__", "__loader__", "__package__", "__path__",
                   "__builtins__", "__class__"}


def _undefined_loads(src, filename):
    """Names read somewhere that are neither local, enclosing, module-level nor builtin."""
    top = symtable.symtable(src, filename, "exec")
    module_names = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()
                    or s.is_namespace() or s.is_parameter()}
    # `import *` / `global x` made inside functions also define module names
    bad = []

    def walk(tab):
        for s in tab.get_symbols():
            if not s.is_referenced():
                continue
            n = s.get_name()
            if n in _MODULE_DUNDERS or hasattr(builtins, n):
                continue
            if s.is_global() or (tab is top):
                if n not in module_names:
                    bad.append((tab.get_name(), n))
            elif s.is_free() or s.is_local() or s.is_parameter():
                continue
        for child in tab.get_children():
            walk(child)

    walk(top)
    # symtable skips annotations on attribute targets (`self.x: List[int] = ...`), so also
    # check every Name load against any binding anywhere in the file (coarse, but robust).
    tree = ast.parse(src)
    bound = set(module_names)
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            bound.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            bound.update((a.asname or a.name).split(".")[0] for a in n.names)
    for n in ast.walk(tree):
        if (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound
                and n.id not in _MODULE_DUNDERS and not hasattr(builtins, n.id)):
            bad.append(("<file>", n.id))
    return sorted(set(bad))


@pytest.mark.parametrize("rel", FILES)
def test_no_part_helpers(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    bad = [n.name for n in tree.body
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and "_part" in n.name
           and any(ch.isdigit() for ch in n.name.split("_part")[-1][:1])]
    assert not bad, f"{rel}: auto-fixer helper chain left behind: {bad}"


@pytest.mark.parametrize("rel", FILES)
def test_no_undefined_names(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert not _undefined_loads(src, rel), f"{rel}: undefined names: {_undefined_loads(src, rel)}"
