"""Shared evidence and tool invocation functions."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


BOARD = "tangnano20k"
PART = "GW2AR-LV18QN88C8/I7"
FAMILY = "GW2A-18C"
IDCODE = 0x0000081B
TAP_IR_LENGTH = 8


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            json.dump(value, file, indent=2)
            file.write("\n")
        except Exception:
            file.close()
            pending.unlink()
            raise
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def tool(preferred, *fallbacks):
    for candidate in (preferred, *fallbacks):
        if candidate and (located := shutil.which(candidate)):
            # Keep the executable name because multi-call launchers dispatch on argv[0].
            return str(Path(located).absolute())
    raise ValueError(f"Executable not found: {preferred or ' / '.join(fallbacks)}")


def run_logged(command, log, timeout, cwd=None, check=True):
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as stream:
        result = subprocess.run(command, cwd=cwd, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT,
                                check=False)
    if check and result.returncode:
        raise ValueError(f"{Path(command[0]).name} exited with status {result.returncode}. See {log}.")
    return result.returncode, log.read_text(encoding="utf-8", errors="replace")
