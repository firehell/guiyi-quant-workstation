"""Launch a Market service from the exact checkout and its verified environment."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys


# Isolated Python omits this script's directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify import API_SOURCE, BUILD_RECEIPT, artifact_identity, smoke, verify_installed_packages, verify_interpreter, verify_source


def main() -> None:
    module, *arguments = sys.argv[1:]
    commit = os.environ.get("GUIYI_RUNTIME_COMMIT", "")
    verify_interpreter()
    verify_source(commit)
    if BUILD_RECEIPT.resolve(strict=True) != BUILD_RECEIPT:
        raise ValueError("MARKET_BUILD_RECEIPT_INVALID")
    receipt = json.loads(BUILD_RECEIPT.read_text())
    expected = artifact_identity(commit)
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("MARKET_BUILD_RECEIPT_INVALID")
    if module == "verify" and not arguments:
        smoke(commit)
        return
    verify_installed_packages()

    sys.path.insert(0, str(API_SOURCE))
    from app.market_release_identity import MARKET_SERVICES

    commands = MARKET_SERVICES | {"weekly-audit-scheduled"}
    if receipt.get("services") != sorted(commands):
        raise ValueError("MARKET_BUILD_RECEIPT_INVALID")
    allowed = (
        module == "app.runtime_entry" and len(arguments) == 1 and arguments[0] in commands
        or module == "app.runtime_cohort" and len(arguments) == 2 and arguments[0] == "warmup"
        and arguments[1] in MARKET_SERVICES | {"market-source-staged"}
        or module == "app.runtime_deployment" and len(arguments) == 4 and arguments[0] == "candidate"
        and arguments[1] in MARKET_SERVICES
    )
    if not allowed:
        raise ValueError("MARKET_LAUNCH_COMMAND_INVALID")
    sys.argv = [module, *arguments]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    try:
        main()
    except (IndexError, KeyError, OSError, ValueError, subprocess.CalledProcessError):
        sys.exit("MARKET_LAUNCH_VALIDATION_FAILED")
