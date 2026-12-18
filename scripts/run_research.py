"""Start a bounded offline study in this checkout."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


def _policy():
    path = Path(__file__).resolve().parents[1] / "services/quant-api/app/offline_research.py"
    spec = spec_from_file_location("offline_research", path)
    policy = module_from_spec(spec)
    spec.loader.exec_module(policy)
    return policy


def admit_direct():
    _policy().admit_direct()


if __name__ == "__main__":
    sys.exit(_policy().main(sys.argv[1:]))
