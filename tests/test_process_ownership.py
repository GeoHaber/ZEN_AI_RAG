"""ZEN_AI_RAG may only stop processes it started and recorded.

2026-11-11: startup "zombie cleanup" killed 23 unrelated processes (Antigravity,
claude.exe, the shared llama-server, MARKET_AI on :8001). A process on one of our
ports, or with our exe name, is NOT ours unless the owned-PID registry says so.
"""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

OWNED_PID, FOREIGN_PID, CLIENT_PID = 50001, 50002, 50003
OWNED_CT, FOREIGN_CT = 1000.0, 2000.0


def _fake_proc(pid, name, ct, cmdline):
    p = MagicMock(name=f"proc{pid}")
    p.pid = pid
    p.name.return_value = name
    p.create_time.return_value = ct
    p.cmdline.return_value = cmdline
    p.parents.return_value = []
    p.children.return_value = []
    p.info = {"pid": pid, "name": name, "cmdline": cmdline}
    return p


@pytest.fixture
def machine(tmp_path):
    """One owned llama-server we recorded, one foreign one (shared engine) on the same port."""
    owned = _fake_proc(OWNED_PID, "llama-server.exe", OWNED_CT, [r"C:\x\_bin\llama-server.exe", "--port", "8021"])
    foreign = _fake_proc(FOREIGN_PID, "llama-server.exe", FOREIGN_CT, [r"C:\Ai\_bin\llama-server.exe", "--port", "8021"])
    client = _fake_proc(CLIENT_PID, "chrome.exe", 3000.0, ["chrome.exe"])
    me = _fake_proc(os.getpid(), "python.exe", 1.0, ["python"])
    procs = {p.pid: p for p in (owned, foreign, client)}

    def process(pid=None):
        if pid is None or pid == os.getpid():
            return me
        if pid in procs:
            return procs[pid]
        import psutil

        raise psutil.NoSuchProcess(pid)

    conns = [
        SimpleNamespace(pid=OWNED_PID, laddr=SimpleNamespace(port=8021), status="LISTEN"),
        SimpleNamespace(pid=FOREIGN_PID, laddr=SimpleNamespace(port=8021), status="LISTEN"),
        # a client whose ephemeral local port happens to equal the target: not a listener
        SimpleNamespace(pid=CLIENT_PID, laddr=SimpleNamespace(port=8021), status="ESTABLISHED"),
    ]
    registry = tmp_path / ".zenai_owned_pids.json"
    registry.write_text(
        '{"%d": {"name": "llama-server.exe", "port": 8021, "create_time": %s}}' % (OWNED_PID, OWNED_CT),
        encoding="utf-8",
    )
    with (
        patch("psutil.Process", side_effect=process),
        patch("psutil.process_iter", return_value=[owned, foreign, client]),
        patch("psutil.net_connections", return_value=conns),
        patch("psutil.pid_exists", side_effect=lambda pid: pid in procs),
        patch("time.sleep"),
    ):
        yield SimpleNamespace(owned=owned, foreign=foreign, client=client, registry=registry)


def _root_utils(machine, monkeypatch):
    import utils

    monkeypatch.setattr(utils.ProcessManager, "_OWNED_PIDS_FILE", machine.registry, raising=False)
    assert hasattr(utils, "kill_process_by_port"), f"stub utils loaded: {utils}"
    return utils


def _src_utils(machine, monkeypatch):
    spec = importlib.util.spec_from_file_location("_src_utils_under_test", ROOT / "src" / "utils.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_OWNED_PIDS_FILE", machine.registry, raising=False)
    return mod


def _killed(p):
    return p.kill.called or p.terminate.called


@pytest.mark.parametrize("load", [_root_utils, _src_utils], ids=["utils.py", "src/utils.py"])
class TestOnlyOwnProcessesAreTouched:
    def test_get_zombies_lists_only_owned(self, load, machine, monkeypatch):
        mod = load(machine, monkeypatch)
        zombies = mod.ProcessManager.get_zombies(ports=[8021], scripts=["llama-server.exe"])
        assert FOREIGN_PID not in zombies
        assert CLIENT_PID not in zombies
        assert OWNED_PID in zombies

    def test_prune_auto_confirm_kills_only_owned(self, load, machine, monkeypatch):
        mod = load(machine, monkeypatch)
        mod.ProcessManager.prune(auto_confirm=True, ports=[8021], scripts=["llama-server.exe"])
        assert not _killed(machine.foreign)
        assert not _killed(machine.client)
        assert _killed(machine.owned)

    def test_prune_with_default_targets_spares_foreign(self, load, machine, monkeypatch):
        """start_llm.py calls prune_zombies(auto_confirm=True) with the default port/script lists."""
        mod = load(machine, monkeypatch)
        mod.prune_zombies(auto_confirm=True)
        assert not _killed(machine.foreign)
        assert not _killed(machine.client)

    def test_kill_process_by_name_spares_unowned(self, load, machine, monkeypatch):
        mod = load(machine, monkeypatch)
        mod.kill_process_by_name("llama-server.exe")
        assert not _killed(machine.foreign)
        assert _killed(machine.owned)

    def test_kill_process_by_port_spares_unowned(self, load, machine, monkeypatch):
        mod = load(machine, monkeypatch)
        mod.kill_process_by_port(8021)
        assert not _killed(machine.foreign)
        assert not _killed(machine.client)
        assert _killed(machine.owned)


def test_descendant_of_owned_pid_is_owned(machine, monkeypatch):
    """A venv python.exe is a launcher; the interpreter holding the socket is its child."""
    utils = _root_utils(machine, monkeypatch)
    machine.owned.children.return_value = [machine.client]
    machine.client.name.return_value = "llama-server.exe"
    machine.client.info["name"] = "llama-server.exe"
    assert sorted(utils.kill_process_by_name("llama-server.exe")) == [OWNED_PID, CLIENT_PID]
    assert not _killed(machine.foreign)


def test_reused_pid_is_not_owned(machine, monkeypatch):
    """A registry entry whose PID now belongs to another process (create_time differs) is not ours."""
    utils = _root_utils(machine, monkeypatch)
    machine.owned.create_time.return_value = OWNED_CT + 500
    utils.kill_process_by_name("llama-server.exe")
    assert not _killed(machine.owned)


def test_self_is_never_owned_even_if_registered(machine, monkeypatch):
    import process_ownership

    entries = {str(os.getpid()): {"name": "python.exe", "create_time": 1.0}}
    assert process_ownership.is_owned(os.getpid(), entries) is False


def test_name_mismatch_alone_is_not_owned(machine):
    import process_ownership

    entries = {str(OWNED_PID): {"name": "zena.exe", "create_time": OWNED_CT}}  # same create_time, other name
    assert process_ownership.is_owned(OWNED_PID, entries) is False


def test_create_time_tolerance_boundary(machine):
    import process_ownership

    near = {str(OWNED_PID): {"name": "llama-server.exe", "create_time": OWNED_CT - 1.0}}
    far = {str(OWNED_PID): {"name": "llama-server.exe", "create_time": OWNED_CT - 3.0}}
    assert process_ownership.is_owned(OWNED_PID, near) is True
    assert process_ownership.is_owned(OWNED_PID, far) is False


def test_descendant_older_than_its_parent_is_not_adopted(machine):
    """A recycled PID: X's ppid points at our child D, but X existed before D, so X is not D's child."""
    import process_ownership

    d = _fake_proc(60001, "python.exe", OWNED_CT + 500, ["python"])
    x = _fake_proc(60002, "chrome.exe", OWNED_CT + 200, ["chrome.exe"])  # after root, before D
    # psutil semantics: children(recursive=True) returns the whole subtree
    machine.owned.children.side_effect = lambda recursive=False: [d, x] if recursive else [d]
    d.children.side_effect = lambda recursive=False: [x]
    entries = {str(OWNED_PID): {"name": "llama-server.exe", "create_time": OWNED_CT}}
    ours = process_ownership.owned_pids(entries)
    assert 60001 in ours and 60002 not in ours


def test_register_owned_pid_ignores_a_non_pid(tmp_path, monkeypatch):
    """Popen mocked in tests yields a MagicMock .pid; registering it must not raise or record anything."""
    import utils

    monkeypatch.setattr(utils.ProcessManager, "_OWNED_PIDS_FILE", tmp_path / "reg.json", raising=False)
    utils.ProcessManager.register_owned_pid(MagicMock(), "llama-server.exe", port=8021)
    assert utils.ProcessManager._load_owned_pids() == {}


def test_registry_write_survives_a_crash_mid_write(tmp_path, monkeypatch):
    """A crash while saving must leave the previous registry readable (11-08 crash zeroed files)."""
    import utils

    reg = tmp_path / "reg.json"
    monkeypatch.setattr(utils.ProcessManager, "_OWNED_PIDS_FILE", reg, raising=False)
    utils.ProcessManager._save_owned_pids({"1": {"name": "a", "create_time": 1.0}})

    real_write = Path.write_text

    def torn_write(self, data, *a, **kw):
        real_write(self, data[:5], *a, **kw)
        raise OSError("power cut")

    with monkeypatch.context() as m:
        m.setattr(Path, "write_text", torn_write)
        utils.ProcessManager._save_owned_pids({"2": {"name": "b", "create_time": 2.0}})
    assert utils.ProcessManager._load_owned_pids() == {"1": {"name": "a", "create_time": 1.0}}


# --- ports -----------------------------------------------------------------

TAKEN_BY_OTHER_APPS = {8001: "MARKET_AI", 8800: "zen_llm_broker", 8110: "llm_general", 8111: "llm_fast", 8809: "zena_chat"}


def _services_ports():
    services = ROOT.parent / "SERVICES.toml"
    ports = dict(TAKEN_BY_OTHER_APPS)
    if services.exists():
        for m in re.finditer(r'name\s*=\s*"([^"]+)"\s*\nport\s*=\s*(\d+)', services.read_text(encoding="utf-8")):
            ports[int(m.group(2))] = m.group(1)
    return ports


def test_llm_port_is_not_another_apps_port():
    from config_system import AppConfig, load_config

    taken = _services_ports()
    for cfg in (AppConfig(), load_config()):
        assert cfg.llm_port not in taken, f"llm_port {cfg.llm_port} belongs to {taken.get(cfg.llm_port)}"
        assert cfg.LLM_API_URL.rstrip("/").endswith(f":{cfg.llm_port}"), cfg.LLM_API_URL


def test_no_shipped_default_points_at_market_ai_port():
    """No shipped code/config, and no test that really connects, targets :8001 (MARKET_AI).

    Mocked URLs inside unit tests never leave the process and are not scanned.
    """
    skip_dirs = {".venv", ".git", "_zena_analisis", "Rustified", "rust_output", "dist_build", "__pycache__",
                 "node_modules", "tests"}
    live_tests = ["test_engine_control.py", "test_llm_lifecycle.py", "stress_test_random_swarm.py"]
    paths = [TESTS / n for n in live_tests if (TESTS / n).exists()]
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for name in filenames:
            if Path(name).suffix in {".py", ".json", ".toml", ".ini", ".bat", ".ps1", ".sh"} and not name.startswith(
                ("scan_", "xray", "_xray")
            ):
                paths.append(Path(dirpath) / name)
    offenders = []
    for path in paths:
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            code = line.split("#", 1)[0] if path.suffix == ".py" else line
            if re.search(r"(?<!\d)8001(?!\d)", code) and "MARKET_AI" not in line and "NO PORT 8001" not in line:
                offenders.append(f"{path.relative_to(ROOT)}:{n}")
    assert not offenders, f"still default to :8001 (MARKET_AI): {offenders}"


# --- tests that start real servers or kill real processes ---------------------

SPAWN_OR_KILL = re.compile(
    r"/\s*\"start_llm\.py\"|\"-m\",\s*\"zena_mode\.server\"|taskkill|"
    r"process_iter\([^)]*\)[\s\S]{0,400}?\.kill\(\)|psutil\.Process\([^)]*\)\.kill\(\)"
)


def _spawning_test_modules():
    out = []
    for path in sorted(TESTS.glob("*.py")):
        if path.name in {"conftest.py", "__init__.py", Path(__file__).name, "run_tests.py"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        # mock-only modules patch Popen ("...Popen") or use it as a Mock spec; only a real call counts
        spawns = re.search(r"subprocess\.Popen\(\s*\n?\s*(cmd|\[)", text) is not None
        if SPAWN_OR_KILL.search(text) and (spawns or ".kill()" in text or "taskkill" in text):
            out.append(path)
    return out


def test_live_server_tests_are_found():
    names = {p.name for p in _spawning_test_modules()}
    for expected in ("test_consensus.py", "test_engine_control.py", "test_llm_chaos.py", "test_llm_lifecycle.py"):
        assert expected in names


@pytest.mark.parametrize("path", _spawning_test_modules(), ids=lambda p: p.name)
def test_live_server_tests_are_opt_in_and_skip_prune(path):
    text = path.read_text(encoding="utf-8", errors="ignore")
    assert re.search(r"pytestmark\s*=[\s\S]{0,40}pytest\.mark\.live_server", text), (
        f"{path.name} must set pytestmark = pytest.mark.live_server"
    )
    if "Popen(" in text:
        assert "ZENA_SKIP_PRUNE" in text, f"{path.name} spawns a server without ZENA_SKIP_PRUNE=1"
    assert "taskkill" not in text, f"{path.name} kills processes by image name"


def test_live_server_hook_skips_marked_items(monkeypatch):
    """The conftest hook alone (not a module's own skipif) keeps live_server tests out of the default run."""
    from tests import conftest

    def item(marked):
        it = MagicMock()
        it.get_closest_marker.side_effect = lambda name: object() if (marked and name == "live_server") else None
        return it

    live, plain = item(True), item(False)
    monkeypatch.delenv("ZENA_RUN_LIVE_SERVER_TESTS", raising=False)
    conftest.pytest_collection_modifyitems(None, [live, plain])
    (mark,), _ = live.add_marker.call_args
    assert mark.name == "skip" and "ZENA_RUN_LIVE_SERVER_TESTS" in mark.kwargs["reason"]
    plain.add_marker.assert_not_called()

    live2 = item(True)
    monkeypatch.setenv("ZENA_RUN_LIVE_SERVER_TESTS", "1")
    conftest.pytest_collection_modifyitems(None, [live2])
    live2.add_marker.assert_not_called()


def test_live_server_marker_is_registered():
    ini = (TESTS / "pytest.ini").read_text(encoding="utf-8")
    assert re.search(r"^\s+live_server:", ini, re.M), "register live_server in tests/pytest.ini (the configfile in use)"


def _start_llm_startup_prune(prune_zombies):
    """Run start_llm.startup_prune without importing start_llm (its import bootstraps pip and logging)."""
    import ast

    tree = ast.parse((ROOT / "start_llm.py").read_text(encoding="utf-8"))
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "startup_prune"), None)
    assert fn is not None, "start_llm.py has no startup_prune(); its prune step ignores ZENA_SKIP_PRUNE"
    ns = {"os": os, "prune_zombies": prune_zombies}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "start_llm.py", "exec"), ns)
    return ns["startup_prune"]


def test_start_llm_honours_skip_prune(monkeypatch):
    called = []
    startup_prune = _start_llm_startup_prune(lambda **kw: called.append(kw) or True)
    monkeypatch.setenv("ZENA_SKIP_PRUNE", "1")
    assert startup_prune() is True and called == []
    monkeypatch.delenv("ZENA_SKIP_PRUNE")
    assert startup_prune() is True and called == [{"auto_confirm": True}]


def test_start_llm_main_uses_startup_prune():
    src = (ROOT / "start_llm.py").read_text(encoding="utf-8")
    assert "if not startup_prune():" in src
    assert "prune_zombies(auto_confirm=True)" not in src.split("async def main")[1]


# --- registry shared by several processes ------------------------------------------

_WRITER = r'''
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
import utils
utils.ProcessManager._OWNED_PIDS_FILE = Path(sys.argv[1])
pid = os.getpid()
for i in range(30):
    utils.ProcessManager._update_registry(lambda e, i=i: e.__setitem__(f"{pid}-{i}", {"name": "x", "create_time": 1.0}))
'''


def test_concurrent_writers_do_not_lose_entries(tmp_path):
    """A server and its expert children all write the registry; a load-modify-save race drops entries."""
    reg = tmp_path / "reg.json"
    script = tmp_path / "writer.py"
    script.write_text(_WRITER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "ZENA_RUN_LIVE_SERVER_TESTS"}
    procs = [subprocess.Popen([sys.executable, str(script), str(reg), str(ROOT)], env=env) for _ in range(6)]
    for p in procs:
        assert p.wait(timeout=120) == 0
    import json

    assert len(json.loads(reg.read_text(encoding="utf-8"))) == 6 * 30


@pytest.mark.parametrize("load", [_root_utils, _src_utils], ids=["utils.py", "src/utils.py"])
def test_kill_tree_refuses_a_pid_that_is_not_ours(load, machine, monkeypatch):
    """kill_tree is handed Popen PIDs; a stale or mocked PID (1002-1004) must never reach a real process."""
    mod = load(machine, monkeypatch)
    mod.ProcessManager.kill_tree(FOREIGN_PID)
    assert not _killed(machine.foreign)


@pytest.mark.parametrize("load", [_root_utils, _src_utils], ids=["utils.py", "src/utils.py"])
def test_kill_tree_stops_our_own_child(load, machine, monkeypatch):
    mod = load(machine, monkeypatch)
    import psutil

    me = psutil.Process(os.getpid())
    me.children.side_effect = lambda recursive=False: [machine.client]
    machine.client.create_time.return_value = 2.0  # started after us
    mod.ProcessManager.kill_tree(CLIENT_PID)
    assert _killed(machine.client)
    assert not _killed(machine.foreign)


def test_ours_to_kill_survives_a_child_exiting_mid_check(machine):
    """One child vanishing between children() and create_time() must not drop the other children."""
    import psutil
    import process_ownership

    gone = _fake_proc(60010, "python.exe", 5.0, ["python"])
    gone.create_time.side_effect = psutil.NoSuchProcess(60010)
    me = psutil.Process(os.getpid())
    me.children.side_effect = lambda recursive=False: [gone, machine.client]
    machine.client.create_time.return_value = 2.0
    ours = process_ownership.ours_to_kill({})
    assert CLIENT_PID in ours and 60010 not in ours


def test_importing_start_llm_keeps_cwd_and_startup_log(tmp_path):
    """Import must not chdir the importer or truncate the operator's startup_debug.log."""
    log = ROOT / "startup_debug.log"
    before = log.stat().st_mtime_ns if log.exists() else None
    env = {k: v for k, v in os.environ.items() if k != "ZENA_RUN_LIVE_SERVER_TESTS"}
    env["ZENA_SKIP_PRUNE"] = "1"
    code = (
        "import os, sys; sys.path.insert(0, sys.argv[1]); cwd = os.getcwd(); import start_llm; "
        "print('CWD_KEPT' if os.getcwd() == cwd else 'CWD_MOVED')"
    )
    r = subprocess.run(
        [sys.executable, "-c", code, str(ROOT)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    out = r.stdout + r.stderr
    assert "CWD_KEPT" in out, out[-1500:]
    after = log.stat().st_mtime_ns if log.exists() else None
    assert after == before, "import truncated startup_debug.log"


def test_importing_start_llm_installs_nothing():
    """Import must not profile-and-pip-install (or exit when pip is absent); only running the script may."""
    patched = ROOT / "requirements.txt.patched"
    before = patched.stat().st_mtime_ns if patched.exists() else None
    env = {k: v for k, v in os.environ.items() if k != "ZENA_RUN_LIVE_SERVER_TESTS"}
    env["ZENA_SKIP_PRUNE"] = "1"
    r = subprocess.run(
        [sys.executable, "-c", "import start_llm; print('IMPORTED')"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    out = r.stdout + r.stderr
    assert "IMPORTED" in out, out[-1500:]
    assert "Checking and installing dependencies" not in out and "pip not found" not in out
    after = patched.stat().st_mtime_ns if patched.exists() else None
    assert after == before, "import rewrote requirements.txt.patched"


_KILL_BY_SCAN = re.compile(r"process_iter\([^)]*\)[\s\S]{0,500}?\.(kill|terminate)\(\)")
_KILL_BY_IMAGE = re.compile(r"\b(taskkill|pkill|killall)\b")


def _kill_by_name_sites(text):
    sites = [m for m in _KILL_BY_SCAN.finditer(text) if not re.search(r"is_owned|owned_pids", m.group(0))]
    return sites + list(_KILL_BY_IMAGE.finditer(text))


def test_no_script_or_test_kills_processes_it_did_not_start():
    """Scripts run ungated under __main__ too, so a live_server mark is not enough (crash_test_scalability.clean_all)."""
    offenders = []
    for folder in ("tests", "scripts", "tools"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if path == Path(__file__):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            offenders += [f"{path.relative_to(ROOT)}:{text[:m.start()].count(chr(10)) + 1}" for m in _kill_by_name_sites(text)]
    assert offenders == []


def test_kill_by_name_detector():
    assert _kill_by_name_sites("for p in psutil.process_iter(['name']):\n    if p.info['name'] == 'x': p.terminate()")
    assert not _kill_by_name_sites("for p in psutil.process_iter(['pid']):\n    if is_owned(p.pid, e): p.kill()")
    assert _kill_by_name_sites('subprocess.run(["taskkill", "/IM", "llama-server.exe"])')
