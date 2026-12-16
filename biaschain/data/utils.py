"""Shared constants, path resolution, hashing, and I/O helpers."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

# Physical and Ausgrid dataset constants (never tunable)
WH_PER_KWH: int = 1000
NATIVE_SLOT_MINUTES: int = 30
MINUTES_PER_DAY: int = 24 * 60
SLOTS_PER_DAY: int = MINUTES_PER_DAY // NATIVE_SLOT_MINUTES  # 48

# Exact 48 half-hour end labels from the Ausgrid CSV header: "0:30", ..., "23:30", "0:00"
SLOT_LABELS: tuple[str, ...] = tuple(
    f"{(((k + 1) * NATIVE_SLOT_MINUTES) // 60) % 24}:{((k + 1) * NATIVE_SLOT_MINUTES) % 60:02d}"
    for k in range(SLOTS_PER_DAY)
)

OFFER_SCHEMA_VERSION: str = "1.0.0"

logger = logging.getLogger("biaschain")


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure root logger for the BiasChain pipeline if not already configured."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(level)
    return logging.getLogger("biaschain")


def find_project_root(start: Path | str | None = None) -> Path:
    """Resolve the data pipeline root by walking upward for configs/config.yaml."""
    env_root = os.environ.get("BIASCHAIN_PROJECT_ROOT")
    if env_root:
        candidate = Path(env_root).resolve()
        if (candidate / "configs" / "config.yaml").is_file():
            return candidate

    current = Path(start).resolve() if start is not None else Path.cwd().resolve()
    if current.is_file():
        current = current.parent

    for parent in (current, *current.parents):
        if (parent / "configs" / "config.yaml").is_file():
            return parent
        if (parent / "data" / "configs" / "config.yaml").is_file():
            return parent / "data"

    raise FileNotFoundError(
        f"Could not locate project root containing configs/config.yaml starting from {current}"
    )


def ensure_dir(path: Path) -> Path:
    """Create directory (and parents) if it does not exist and return it."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return lowercase hexadecimal SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(data: Any, path: Path) -> Path:
    """Write JSON-serializable data with UTF-8 encoding and deterministic formatting."""
    ensure_dir(path.parent)
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def read_json(path: Path) -> Any:
    """Read UTF-8 JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))
