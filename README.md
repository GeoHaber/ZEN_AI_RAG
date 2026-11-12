# ZEN_AI_RAG — Zena AI with RAG & Local LLM

Full-stack AI assistant with **Retrieval-Augmented Generation**, local LLM inference via **llama-cpp**, and a NiceGUI web UI — designed to run entirely offline.

## Features

- **Local LLM inference** — llama-cpp server with auto-model discovery and GPU/CPU selection
- **RAG pipeline** — BGE embeddings, semantic chunking, Qdrant vector search, layout-aware PDF parsing
- **Enhanced RAG Pipeline** — 22+ SOTA modules with adaptive query routing (see [Core Modules](#core-modules))
- **Multi-format ingestion** — PDF, DOCX, XLSX, web pages, code files (30+ types)
- **NiceGUI UI** — dark mode, RAG badges, chat interface, settings sidebar, pipeline selector
- **Pre-flight validation** — auto-checks binary, models, and dependencies on startup
- **Multi-model support** — auto-discovers GGUF models, switch models live
- **Zena AI personality** — customizable AI assistant with enhanced capabilities
- **[RAG Test Bench](bench/)** — lightweight Flask app for A/B testing RAG pipelines side-by-side

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Launch (auto-validates and starts llama-cpp server + NiceGUI UI)
python start_llm.py
```

Or use the batch/shell scripts:

```bash
# Windows
Run_Me.bat

# Linux/macOS
./Run_Me.sh
```

## Architecture

```
start_llm.py                     # Entry point — delegates to zena_mode/server.py
app.py + ui_flet/                # Flet UI (Run_Me.bat -> zena_flet.py shim -> app.py; server.py launches it too)
legacy/nicegui_ui/               # NiceGUI UI, retired 2026-11-12 (reference only)
zena_mode/
├── server.py                    # Orchestrator: model engines, health checks, HTTP endpoints
├── rag_manager.py               # Thread-safe RAG state proxy (uses RLock)
config.py                        # Configuration management (ports, model paths, dirs)
model_manager.py                 # Model discovery and hot-swap
```

### Core Modules (Core/)

The enhanced RAG pipeline consists of 22+ industry-best modules orchestrated by `EnhancedRAGService`:

| Module | File | Description |
|--------|------|-------------|
| **Query Router** | `Core/query_router.py` | Intent classification → adaptive pipeline selection (simple/analytical/multi-hop/aggregate/temporal) |
| **Query Rewriter** | `Core/query_rewriter.py` | Multi-query expansion via LLM or templates |
| **HyDE Retrieval** | `Core/hyde_retrieval.py` | Hypothetical document embeddings for improved recall |
| **Contextual Retrieval** | `Core/contextual_retrieval.py` | Anthropic-style chunk enrichment with document context |
| **Parent Document Retrieval** | `Core/parent_document_retrieval.py` | Hierarchical small-to-big context expansion |
| **Knowledge Graph** | `Core/knowledge_graph.py` | Entity-relation graph with SQLite backend |
| **Graph RAG** | `Core/graph_rag.py` | Community detection and global/local Q&A strategies |
| **Advanced Reranker** | `Core/reranker_advanced.py` | 5-signal reranking: semantic, position, density, answer-type, source credibility |
| **Smart Deduplicator** | `Core/smart_deduplicator.py` | Multi-strategy dedup: exact, boilerplate, structural, semantic, shingle |
| **Contextual Compressor** | `Core/contextual_compressor.py` | Query-focused chunk compression to reduce noise |
| **Corrective RAG** | `Core/corrective_rag.py` | Self-healing retrieval with quality grading (CORRECT/AMBIGUOUS/INCORRECT) |
| **FLARE Retrieval** | `Core/flare_retrieval.py` | Forward-looking active retrieval for uncertain answers |
| **Conflict Detector** | `Core/conflict_detector.py` | Cross-source numerical, temporal, and factual conflict detection |
| **Hallucination Detector** | `Core/hallucination_detector_v2.py` | Multi-signal detection: ungrounded, NLI contradiction, numerical, causal |
| **Confidence Scorer** | `Core/confidence_scorer.py` | Multi-factor quality assessment with risk levels |
| **Follow-Up Generator** | `Core/follow_up_generator.py` | Context-aware follow-up question generation |
| **Answer Refinement** | `Core/answer_refinement.py` | Post-generation quality pipeline (hallucination fix, completeness, consistency) |
| **Metrics Tracker** | `Core/metrics_tracker.py` | Query/index event tracking with latency percentiles and cache hit rates |
| **Zero-Waste Cache** | `Core/zero_waste_cache.py` | Two-tier semantic cache: answer-level (T1) + context-level (T2) with fingerprint validation |
| **Inference Guard** | `Core/inference_guard.py` | Crash diagnostics, memory snapshots, performance profiling |
| **Prompt Templates** | `Core/prompt_focus.py` | 12+ built-in templates (Medical, Legal, Business, Technical, Research) with 7 focus modes |
| **Evaluation** | `Core/evaluation.py` | Answer quality (faithfulness, relevance, completeness, conciseness) + retrieval metrics (Precision@K, Recall@K, MRR, F1) |

### Pipeline Flow

```
Query → QueryRewriter → QueryRouter → [Strategy Selection]
                                         │
                    ┌────────────────────┤
                    ▼                    ▼
              Simple Path          Analytical Path
              (fast)               (full SOTA)
                    │                    │
                    ▼                    ▼
              Retrieve            HyDE + Retrieve
                    │                    │
                    └────────┬───────────┘
                             ▼
                    Parent Document Expand
                             ▼
                    Smart Deduplicator
                             ▼
                    Advanced Reranker
                             ▼
                    Conflict Detector
                             ▼
                    Contextual Compressor
                             ▼
                    Corrective RAG (CRAG)
                             ▼
                    FLARE (if uncertain)
                             ▼
                    LLM Generate Answer
                             ▼
                    Post-Processing:
                    ├── Hallucination Detection
                    ├── Confidence Scoring
                    ├── Follow-Up Generation
                    └── Metrics Recording
```

## UI Features

- **Pipeline selector**: Choose between Standard RAG and Enhanced (SOTA) pipeline
- **Live metadata display**: Routing intent, pipeline stages, latency, confidence score, hallucination probability
- **CRAG feedback**: Retrieval grade and corrections applied
- **FLARE status**: Iteration count and sub-queries generated
- **Conflict alerts**: Cross-source contradictions detected
- **Follow-up suggestions**: Context-aware next questions

## Running Tests

```bash
# All tests (uses the test runner with server lifecycle management)
python run_tests.py

# Core module tests only (94 tests, fast)
python -m pytest tests/test_core_modules.py -v

# Enhanced RAG integration tests (38 tests)
python -m pytest tests/test_enhanced_rag.py -v

# Deep audit tests — KnowledgeGraph, Pydantic models, pipeline integration (67 tests)
python -m pytest tests/test_deep_audit.py -v

# All three test suites (199 tests)
python -m pytest tests/test_core_modules.py tests/test_enhanced_rag.py tests/test_deep_audit.py -v

# With coverage
python run_tests.py --coverage

# Tests that start a real server or kill real processes are skipped by default
ZENA_RUN_LIVE_SERVER_TESTS=1 python -m pytest tests/test_consensus.py
```

Tests marked `live_server` start real servers; they run only with
`ZENA_RUN_LIVE_SERVER_TESTS=1`. See [docs/PROCESS_SAFETY.md](docs/PROCESS_SAFETY.md).

## Dependencies

- `llama-cpp-python` — local GGUF model inference
- `nicegui` — web UI
- `sentence-transformers` — BGE embeddings + cross-encoder reranking
- `qdrant-client` — vector database
- `beautifulsoup4`, `PyMuPDF` — document parsing
- `pydantic` — data validation for RAG models
- `psutil` — process/memory monitoring for inference guard

## Configuration

- `config.py` / `config.json` — Ports (default engine: 8021; 8001 belongs to MARKET_AI), model paths, directories.
  Port map and the rule that ZEN_AI_RAG only stops processes it started: [docs/PROCESS_SAFETY.md](docs/PROCESS_SAFETY.md)
- `settings.json` — User preferences (theme, voice, RAG settings)
- `data/user_settings.json` — UI preferences shared by the Flet and NiceGUI UIs (language, dark mode, ...)
- `data/custom_prompts.json` — User-created prompt templates

## Code Quality — X-Ray v4 Release Review (September 2026)

`python -m xray4 review .` (X-Ray v4, run from the X_Ray_v4 repository) judges
the repository against eight gates, each with its evidence:

| Gate | Status |
|------|--------|
| Every Python file parses | pass (fixed 2026-09-25, see below) |
| No HIGH finding from the rules | FAIL — 40 (eval/exec, innerHTML, unguarded href, …) |
| No name used that is never defined | FAIL — 193 NameErrors waiting (e.g. `zena_mode/scraper.py` `_do_scrape_setup_part1_part2` uses `self`, `start_time`, `failed_urls`) |
| Every call the UI makes reaches a route | pass |
| No import cycle at import time | pass |
| The application does not import its tests | FAIL — `ui/quality_dashboard.py` imports `tests/run_quality_bench.py` |
| No documentation that says something false | FAIL — 4 misplaced docstrings, 1 false caller |
| Every check ran | pass |

**Repaired 2026-09-25: seven files that did not parse.** X-Ray v3's auto-fixer
(commit `ef188080` and earlier runs) had left `zena.py`,
`zena_mode/conversation_memory.py`, `src/inference_guard_rust_bridge.py` and
four test files unparseable: `os.environ.get("K", "") = v` and
`del os.environ.get(...)` (restored to `os.environ["K"]`), `print(...)  pass`
on one line, a `try/except` inserted inside a call's keyword arguments, and a
`json.loads` wrapped in `try/except: pass` inside `pytest.raises` (a test that
could never pass). All seven compile again.

Known, not yet addressed: 9 tests in the repaired files fail because they had
gone stale while they could not run (`config_system._env_str`/`_env_int`,
`AppConfig.external_llm`, `zena_mode.server.kill_process_tree`/`psutil` no
longer exist; one branding check finds legacy names). `rag_core` is not
installed in the local environments, so `zena_mode` does not import.

**Repaired 2026-11-11: functions the auto-fixer split apart.** The same fixer
had moved methods into module-level `_x_partN(self)` helpers, so classes silently
lost them (`VoiceManager.transcribe`, `DirectoryScanner.scan`,
`IntelligentRouter.route`, `MicrophoneHealer.auto_heal`, ...), and split UI
builders so they lost `page`, `state` and their widgets (all of `ui_flet/`,
`zena.py`'s drawer setup), raising NameError when used; `ui_flet/rag_panel.py`
did not compile. Files with a clean version in history were restored from it
(later commits were only auto-fix passes); the rest were rebuilt as single
functions. `tests/test_split_helpers_restored.py`,
`tests/test_ui_flet_not_mangled.py` and `tests/test_core_not_mangled.py` fail on
the previous versions and keep it from coming back.

**Repaired 2026-11-12: follow-ups from a review of those repairs.**

- *NiceGUI UI (`zena.py`).* `@ui.page("/")` had been moved onto a helper, so "/"
  rendered a half page whose Settings and RAG buttons did nothing and the real
  page (`nebula_page`) never ran. It is back on `nebula_page`. The page, its
  Settings dialog and `ui/bootstrap.py` read config that `AppConfig` lost with the
  old `SettingsManager` (`config.language`, `appearance`, `ai_model`, `voice`,
  `chat`, `system`, `external_llm`, `save()`, `reset()`, `zena_mode_enabled`,
  `get_mgmt_url()`, `get()`); `config_system.AppConfig` has them again. Preferences
  persist to `data/user_settings.json` next to the Flet UI's keys (API keys are
  never written). `ui/bootstrap.py` now imports `feature_detection` and
  `cleanup_policy` from `scripts/`, where they live, and the Telegram/WhatsApp
  gateways are imported only when configured, so a missing optional package no
  longer stops the page from loading. `tests/test_nicegui_page.py` guards all this.
  Importing `zena.py` starts the backend server (`auto_start_backend`); tests set
  `ZENA_NO_BACKEND_AUTOSTART=1` so they never spawn one.
- *Flet UI on flet 0.80.* `Dropdown.on_change` became `on_select` (passing
  `on_change=` crashed the Settings dialog; assigning it was a silent no-op), and
  several constructors used argument names 0.80 rejects. The Settings dialog also
  opened in English whatever the saved language. `tests/test_ui_flet_api.py` checks
  every Flet constructor keyword and handler against the installed flet.
- *Process safety.* `src/utils.py`'s `kill_tree` had no ownership check; both
  `kill_tree`s now use `process_ownership.ours_to_kill`. No script or test may kill
  by process scan or image name (`crash_test_scalability.py` terminated every
  `llama-server.exe`). Importing `start_llm` no longer changes the cwd or truncates
  `startup_debug.log`. Details: [docs/PROCESS_SAFETY.md](docs/PROCESS_SAFETY.md).
- *Smaller.* `zena_mode/heart_and_brain.py` no longer raises at import when
  `local_llm` is missing (it also finds the copy in `dist_build/_staging`);
  `tests/test_zen_integration.py` asserts instead of returning `False`; the last
  imports of the deleted `security` module are gone; tests no longer write the
  operator's `data/user_settings.json` through either writer.

## License

MIT
