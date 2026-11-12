import sys
import os
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent.resolve()
sys.path.insert(0, str(BASE_DIR))


def check_import(module_name):
    """Import one module and report; a script helper, not a pytest test."""
    try:
        print(f"Testing import: {module_name}...", end="", flush=True)
        __import__(module_name)
        print(" OK")
        return True
    except Exception as e:
        print(f" FAILED: {e}")
        import traceback

        traceback.print_exc()
        return False



def main():
    print("\n--- ZenAI Deep Import Verification ---\n")

    modules = [
        "config_system",
        "utils",
        "nicegui",
        "zena_mode.server",
        "model_manager",
        "voice_service",
        "async_backend",
    ]

    all_ok = True
    for m in modules:
        if not check_import(m):
            all_ok = False

    if all_ok:
        print("\n✅ All core modules import successfully.")
    else:
        print("\n❌ some imports FAILED. Check the errors above.")
    return all_ok


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
