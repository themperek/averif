"""Load this project's measures.py even when other examples are on sys.path."""

import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load_measures():
    # Other examples also export `measures`; bind the name to this project's file.
    sys.path = [p for p in sys.path if Path(p).resolve() != _ROOT]
    sys.path.insert(0, str(_ROOT))
    spec = importlib.util.spec_from_file_location("measures", _ROOT / "measures.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["measures"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


measures = _load_measures()
