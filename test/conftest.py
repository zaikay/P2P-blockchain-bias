"""Pytest configuration for BiasChain market & Anvil tests."""

import sys
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent

for _p in (_PROJECT_ROOT, _TEST_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
