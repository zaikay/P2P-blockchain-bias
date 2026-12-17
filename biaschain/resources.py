"""Locate assets installed with the BiasChain distribution."""

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


def find_installed_asset(directory: str, filename: str) -> Path | None:
    try:
        package = distribution("biaschain")
    except PackageNotFoundError:
        return None

    suffix = ("share", "biaschain", directory, filename)
    for entry in package.files or ():
        if entry.parts[-len(suffix):] == suffix:
            path = Path(entry.locate())
            if path.is_file():
                return path
    return None
