# -*- coding: utf-8 -*-
"""
zena.py - Zena AI Chat Interface
Elegant, professional chatbot with RAG capabilities
"""
import sys
import uuid

from nicegui import app, ui

from config_system import config, EMOJI, is_dark_mode
from ui_state import UIState
from ui.bootstrap import setup_crash_handler, setup_logging, initialize_services
from ui.background import start_background_gateways, run_system_checks
from ui.handlers import UIHandlers
from ui.rag_interface import setup_rag_dialog
from ui_components import setup_common_dialogs, setup_drawer
from ui.layout import build_page
from ui.theme_setup import setup_app_theme
from ui.testing import register_test_endpoints
from ui.styles import Styles
from ui.locales import get_locale


# --- Modular Setup ---
def setup_app():
    """Setup app."""
    setup_crash_handler()
    logger = setup_logging()
    start_background_gateways()
    services = initialize_services()
    return {
        "logger": logger,
        "services": services,
        "rag_system": services["rag_system"],
        "universal_extractor": services["universal_extractor"],
        "conversation_memory": services["conversation_memory"],
        "upload_cleanup": services["upload_cleanup"],
        "ZENA_CONFIG": services["ZENA_CONFIG"],
        "ZENA_MODE": services["ZENA_MODE"],
    }


def mount_static():
    import os

    os.makedirs("_static/rag_images", exist_ok=True)
    app.add_static_files("/rag_images", "_static/rag_images")


def get_backend():
    try:
        from async_backend import AsyncZenAIBackend
        if "--mock" not in sys.argv:
            return AsyncZenAIBackend()
    except ImportError:
        pass
    try:
        from mock_backend import MockAsyncBackend
        return MockAsyncBackend()
    except ImportError:
        pass
    # Minimal fallback so the UI can still render
    from _backend_stub import StubBackend
    return StubBackend()


app_state = setup_app()
mount_static()
backend = get_backend()
logger = app_state["logger"]
services = app_state["services"]
rag_system = app_state["rag_system"]
universal_extractor = app_state["universal_extractor"]
conversation_memory = app_state["conversation_memory"]
upload_cleanup = app_state["upload_cleanup"]
ZENA_CONFIG = app_state["ZENA_CONFIG"]
ZENA_MODE = app_state["ZENA_MODE"]


def _do_nebula_page_setup():
    """Per-client state for the "/" page: session, theme, page app_state and handlers.

    The page itself is nebula_page (decorated below). An X-Ray auto-fix had moved
    @ui.page("/") onto this helper, so "/" rendered a half page whose Settings and RAG
    buttons called handler methods that do not exist, and nebula_page never ran.
    """
    ui_state = UIState()
    ui_state.session_id = str(uuid.uuid4())[:8]
    logger.info(f"[Session] New client session: {ui_state.session_id}")

    setup_app_theme()
    page_state = {
        "rag_enabled": ZENA_CONFIG.get("rag_enabled", True) if ZENA_MODE else False,
        "rag_pipeline_mode": "classic",
        "rag_last_mode": "-",
        "rag_last_intent": "-",
        "rag_last_stages": "-",
        "rag_last_latency": "-",
        "rag_last_confidence": "-",
        "rag_last_hallucination": "-",
        "open_rag_dialog": lambda: None,  # replaced by setup_rag_dialog
    }

    handlers = UIHandlers(
        ui_state=ui_state,
        app_state=page_state,
        rag_system=rag_system,
        universal_extractor=universal_extractor,
        conversation_memory=conversation_memory,
        async_backend=backend,
    )
    return page_state, handlers, ui_state


@ui.page("/")
async def nebula_page():
    """The NiceGUI "/" page: header, drawer, chat, dialogs (ui.layout.build_page)."""
    app_state, handlers, ui_state = _do_nebula_page_setup()

    def on_language_change(code):
        ui.notify(f"Switching to {code}...", color="info")
        config.language.ui_language = code
        config.save()
        ui.run_javascript("window.location.reload()")

    def dialog_factory():
        return setup_common_dialogs(
            backend,
            app_state,
            on_language_change=on_language_change,
            on_dark_mode=lambda is_dark: update_theme(is_dark),
        )

    def rag_dialog_factory():
        return setup_rag_dialog(app_state, ZENA_MODE, ZENA_CONFIG, get_locale(), rag_system, Styles)

    def drawer_factory():
        # Note: config is imported from config_system
        return setup_drawer(backend, rag_system, config, dialogs, ZENA_MODE, EMOJI, app_state)

    # 6. Assemble Layout
    dialogs = dialog_factory()
    layout = build_page(ui_state, handlers, drawer_factory, rag_dialog_factory)
    header = layout["header"]
    drawer = layout["drawer"]

    # 7. Initialize Dark Mode
    from settings import is_dark_mode

    saved_dark_mode = is_dark_mode()
    ui.dark_mode(value=saved_dark_mode)

    def update_theme(is_dark: bool):
        """Update theme."""
        if is_dark:
            header.props("dark")
            drawer.props("dark")
            ui.query("body").classes(remove="bg-gray-50 text-gray-900", add="bg-slate-900 text-white")
        else:
            header.props(remove="dark")
            drawer.props(remove="dark")
            ui.query("body").classes(remove="bg-slate-900 text-white", add="bg-gray-50 text-gray-900")
        ui.run_javascript('if(typeof syncDarkMode === "function") syncDarkMode();')

    update_theme(saved_dark_mode)

    # 8. Background Tasks (Per-Client)
    # Check backend health periodically
    import asyncio

    asyncio.create_task(handlers.check_backend_health())

    # Periodic cleanup
    ui.timer(10.0, lambda: upload_cleanup.cleanup(), once=True)
    ui.timer(6 * 3600, lambda: upload_cleanup.cleanup())


# 4. Register Global Events
register_test_endpoints()
# start_background_gateways() moved to top


@app.on_startup
async def on_startup():
    """On startup."""
    import asyncio

    asyncio.create_task(run_system_checks())
    if ZENA_MODE and rag_system:
        # Re-index if needed? bootstrap handled indexing.
        pass


def start_app():
    """Entry point for NiceGUI application."""
    import os
    from config_system import is_dark_mode
    from utils import ProcessManager

    # --- Zombie & Conflict Protection ---
    ui_port = getattr(config, "ui_port", 8080)

    # Skip port checks if launched from server (ZENA_SKIP_PRUNE is set)
    if not os.environ.get("ZENA_SKIP_PRUNE"):
        from utils import is_port_active

        if is_port_active(ui_port):
            logger.warning(f"[!] Port {ui_port} is already active. Pruning owned stale UI...")
            ProcessManager.prune_owned(ports=[ui_port])
            if is_port_active(ui_port):
                logger.error(f"[!] Port {ui_port} is held by a process not recorded as started by ZEN_AI_RAG. Startup may fail.")

        # Check for owned stale child processes only (never kill unrelated processes)
        ProcessManager.prune_owned()

    if "NICEGUI_SCREEN_TEST_PORT" not in os.environ:
        os.environ["NICEGUI_SCREEN_TEST_PORT"] = "8081"

    # Local Device Mode (Native window)
    ui.run(title="ZenAI", dark=is_dark_mode(), port=8080, reload=False, native=False)


if __name__ == "__main__":
    try:
        start_app()
    except Exception as e:
        import traceback
        import time

        # Use safe characters for terminal to avoid UnicodeEncodeError on Windows
        error_msg = f"\n[!] FATAL ZENA UI ERROR: {e}\n"
        try:
            print(error_msg)
            pass
        except UnicodeEncodeError:
            print(f"\n[!] FATAL ZENA UI ERROR: {str(e).encode('ascii', 'ignore').decode()}\n")

        # Log to file for silent crashes (force utf-8)
        with open("ui_fatal_crash.txt", "w", encoding="utf-8") as f:
            f.write(error_msg)
            traceback.print_exc(file=f)

        traceback.print_exc()
        time.sleep(5)
        sys.exit(1)
