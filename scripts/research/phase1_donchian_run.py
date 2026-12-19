"""Launch one local historical research job with the configured, pinned Plus interpreter."""

import os
from pathlib import Path
import sys

from app.api.workstation_settings import PLUS, PROFILE, profile
from app.runtime_handover import runtime_directory


def main():
    runner = Path(__file__).resolve().with_name("phase1_donchian_native.py")
    root = runner.parents[2]
    values, _ = profile(runtime_directory() / PROFILE)
    env = {
        **os.environ,
        **{k: values[k] for k in PLUS},
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join(
            str(root / path)
            for path in (
                "services/quant-api",
                "packages/quant-core",
                "scripts/research",
            )
        ),
    }
    command = [values["GUIYI_BACKTEST_PLUS_PYTHON"], str(runner), *sys.argv[1:]]
    os.execve(command[0], command, env)


if __name__ == "__main__":
    main()
