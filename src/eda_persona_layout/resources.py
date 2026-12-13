"""Locate shared data in a checkout, a desktop build or an installed wheel."""

import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

PACKAGE_NAME = "eda-persona-layout"


def bundled_directory(relative: str) -> Path | None:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    if (root / relative).is_dir():
        return root / relative
    try:
        package = distribution(PACKAGE_NAME)
    except PackageNotFoundError:
        return None
    # pip --target relocates data alongside the package. Normal installs list
    # the prefix-relative share path in RECORD instead.
    share = f"share/{PACKAGE_NAME}/{relative}"
    adjacent = Path(package.locate_file(share))
    if adjacent.is_dir():
        return adjacent
    for file in package.files or ():
        prefix, found, _ = file.as_posix().partition(share + "/")
        if found:
            installed = Path(package.locate_file(prefix + share))
            if installed.is_dir():
                return installed
    return None
