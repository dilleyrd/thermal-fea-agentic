"""Finding files a model refers to (imported geometry, a stored initial field).

A model saved inside a study names such a file by its portable name ``assets/<name>``
instead of an absolute path. The folders that hold those files are registered here by the
program that opens the study (server or worker). Ordinary paths work as before.
"""

from __future__ import annotations

import threading
from pathlib import Path

#: Prefix of a portable file name.
ASSET_PREFIX = "assets/"
_LOCK = threading.Lock()
_FOLDERS: list[Path] = []


def add_asset_folder(folder: str | Path) -> None:
    """Search ``folder`` for portable file names (the newest folder is searched first)."""
    path = Path(folder)
    with _LOCK:
        if path in _FOLDERS:
            _FOLDERS.remove(path)
        _FOLDERS.insert(0, path)


def remove_asset_folder(folder: str | Path) -> None:
    """Stop searching ``folder``."""
    with _LOCK:
        if Path(folder) in _FOLDERS:
            _FOLDERS.remove(Path(folder))


def resolve_file(path: str | Path) -> Path:
    """The file on this computer for a stored path (unchanged when it is not portable).

    Only a plain file name after ``assets/`` is looked up, so a stored name can never leave
    the registered folders. Files in them carry their content hash in the name, so equal
    names in two studies are the same file.
    """
    text = str(path).replace("\\", "/")
    if text.startswith(ASSET_PREFIX):
        name = text[len(ASSET_PREFIX):]
        if name and "/" not in name and ":" not in name and name not in (".", ".."):
            with _LOCK:
                folders = list(_FOLDERS)
            for folder in folders:
                if (folder / name).is_file():
                    return folder / name
    return Path(path)
