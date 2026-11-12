# Process safety: ZEN_AI_RAG only stops what it started

## Why this exists

On 2026-11-11 a test run (`tests/test_consensus.py`) started the real server. Its
startup "zombie cleanup" listed claude.exe, Antigravity.exe, chrome.exe and
language_server.exe as port conflicts and terminated 23 processes, including the
shared llama-server in `C:\Ai\_bin` and the Zen LLM broker on :8800. Antigravity
crashed. The same cleanup also killed whatever held port 8001, which is
MARKET_AI's port.

Two bugs combined. The port filter in `ProcessManager.get_zombies` was inverted:
`if port in targets and status != "LISTEN": continue` skipped only the ports it
meant to check, so every socket on every other port became a "zombie". And the
kill paths matched by port or exe name alone, so anything on our ports or named
`llama-server.exe` qualified.

## The contract

A process may be stopped by ZEN_AI_RAG only if ZEN_AI_RAG started it. Port and exe
name never qualify on their own.

`process_ownership.py` is the one predicate every kill path uses:

- **Registry.** When ZEN_AI_RAG spawns a child (llama-server, expert servers, the
  UI, the backend from `ui/background.py`), it records the PID, name, port and
  create time in `.zenai_owned_pids.json` (git-ignored) via
  `ProcessManager.register_owned_pid`.
- **Owned** means: in the registry, create time within 2 s of the recorded one
  (so a recycled PID is not ours), recorded name matches, and not this process or
  one of its ancestors.
- **Descendants** of an owned process are owned too, walked one level at a time
  and only when a child is no older than its parent. Needed because on Windows a
  venv `python.exe` is a launcher: the PID `Popen` returns is not the interpreter
  holding the socket.
- **Locking.** Every registry load-modify-save holds a thread lock and a file
  lock (`.zenai_owned_pids.json.lock`) shared by all ZEN_AI_RAG processes. Writes
  are atomic (temp file + replace). If the lock stays busy, the write is skipped:
  the process is then not recognised as ours, which fails closed.

What uses it: `get_zombies`, `prune`, `prune_owned`, `kill_process_by_name`,
`kill_process_by_port` (LISTEN sockets only) and `kill_tree`, in both `utils.py`
and `src/utils.py`, and `scripts/kill_port_8002.py`. `kill_tree` asks
`process_ownership.ours_to_kill(entries)`: the registry's owned PIDs plus our own
live children that are no older than this process (each child checked on its own,
so one that exits mid-check does not void the rest). A PID outside that set is
refused with a warning. A port held by anything else is reported as "not recorded
as started by ZEN_AI_RAG" and left alone; startup then fails with that message
instead of killing it.

## Ports

| Port | Owner |
|------|-------|
| 8001 | MARKET_AI. Never use it here. |
| 8021 | ZEN_AI_RAG LLM engine (`llm_port`, default since 2026-11-11) |
| 8002 / 8003 / 8080 | ZEN_AI_RAG hub, voice, UI |
| 8005+ | ZEN_AI_RAG swarm experts |
| 8110, 8111, 8800, 8809 | zen_core_libs (shared engine, broker, chat). Never touch. |

The machine-wide map is `GeoHab/SERVICES.toml`.
`tests/test_process_ownership.py::test_no_shipped_default_points_at_market_ai_port`
fails if shipped code, config, or a test that really connects uses 8001.

## Tests that start or kill real processes

They are marked `pytestmark = pytest.mark.live_server` and skipped unless you opt in:

```bash
ZENA_RUN_LIVE_SERVER_TESTS=1 python -m pytest tests/test_consensus.py
```

The skip lives in `tests/conftest.py` (pytest's rootdir is `tests/`, configfile
`tests/pytest.ini`; the root `conftest.py` and `pytest.ini` are not read). Servers
these tests spawn get `ZENA_SKIP_PRUNE=1`, so they never prune the machine.
`test_process_ownership.py` fails if a module that spawns `start_llm.py` or
`zena_mode.server`, or kills by image name, is not marked.

A `live_server` mark only gates pytest; `python tests/x.py` runs the module's
`__main__` ungated. So no file under `tests/`, `scripts/` or `tools/` may stop a
process found by scanning (`process_iter(...)` then `.kill()`/`.terminate()`)
unless it checks ownership (`is_owned` / `owned_pids`), and `taskkill`, `pkill`
and `killall` are banned outright
(`test_no_script_or_test_kills_processes_it_did_not_start`). This caught
`tests/crash_test_scalability.py::clean_all`, which terminated every
`llama-server.exe` on the machine; it now calls `utils.kill_process_by_name`.

`start_llm.py` does nothing at import: hardware profiling, the dependency install,
the folder-picker in `validate_paths`, the `chdir` to the script folder and the
`startup_debug.log` handler (opened with mode `w`, so importing used to truncate
the operator's log) all run only when it is launched (`launch_setup()` in
`__main__`).

## Checks

`tests/test_process_ownership.py` (each guard mutation-tested: removing it turns a
test red; the `kill_tree` tests run against both `utils.py` and `src/utils.py`),
`tests/test_zombie_cleanup.py` (a real listener we registered is killed, an
unregistered one survives), `tests/test_break_it.py::TestProcessManagement`.

Tests never write the operator's `data/user_settings.json`: the autouse fixture in
`tests/conftest.py` redirects both writers (`ui_flet.persistence.SETTINGS_FILE` and
`config_system._SETTINGS_PATH`) to a temp file.
