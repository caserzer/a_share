"""Load the fingerprinted EP48 execution environment without changing its outputs."""

from pathlib import Path
import sys
import importlib.util

RUN = Path(__file__).resolve().parents[1]
ROOT = RUN.parent
OUT = RUN / "results"
PARENT = next(ROOT.parent.glob("48_*"))
sys.path.insert(0, str(PARENT / "execution_r2/code"))
parent = importlib.import_module("account48")


def load_local(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "code" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


contract = load_local("contract49", "registration_contract.py")
verify = load_local("verify49", "verify_registration.py")
