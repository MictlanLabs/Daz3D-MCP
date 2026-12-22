from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path

REPLACE_ATTEMPTS = 20
REPLACE_PAUSE = 0.05


def _temp_beside(path: Path) -> Path:
    return path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")


def _replace(temp: Path, path: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_PAUSE)


def copy_file_atomic(source: Path, target: Path) -> None:
    temp = _temp_beside(target)
    try:
        shutil.copyfile(source, temp)
        _replace(temp, target)
    finally:
        remove_file(temp)


def write_json_atomic(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = _temp_beside(path)
    text = json.dumps(data, indent=1, ensure_ascii=False)
    try:
        with open(temp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _replace(temp, path)
    finally:
        remove_file(temp)


def read_json_object(path: Path) -> dict[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def remove_file(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
