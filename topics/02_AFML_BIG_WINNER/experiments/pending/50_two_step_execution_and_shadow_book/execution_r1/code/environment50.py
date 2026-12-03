from pathlib import Path
import importlib.util
import sys

RUN = Path(__file__).resolve().parents[1]
ROOT = RUN.parent
OUT = RUN / "results"
EP49 = next(ROOT.parent.glob("49_*"))
EP48 = next(ROOT.parent.glob("48_*"))
sys.path.insert(0, str(EP49 / "execution_r1/code"))
from inputs49 import parent as parent  # noqa: E402


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "code" / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


contract = module("contract50", "registration_contract.py")
verify = module("verify50", "verify_registration.py")
