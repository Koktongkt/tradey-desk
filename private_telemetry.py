"""Owner-only append for private monitoring telemetry.

Monitoring rows (cycle-failure diagnostics, gate events) must never enter the
SQLite trading journal: its readers verify every stream, so a monitoring
stream there could break the watchdog snapshot or make a torn monitoring line
halt trading reads. This writer takes no ledger lock and does no fsync; it
refuses symlinks, hard links, foreign owners and a non-0700 private/ dir.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

MAX_ROW_BYTES = 8192


def append_private_row(root: Path, directory: str, filename: str, row: dict,
                       max_bytes: int = MAX_ROW_BYTES) -> bool:
    """Append one JSON row to ``root/directory/filename``; False if refused."""
    data = (json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
    if len(data) > max_bytes or "/" in directory or "/" in filename:
        return False
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.mkdir(directory, mode=0o700, dir_fd=root_fd)
        except FileExistsError:
            pass
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        try:
            info = os.fstat(dir_fd)
            if info.st_uid != os.geteuid() or (directory == "private" and stat.S_IMODE(info.st_mode) != 0o700):
                return False
            fd = os.open(filename, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=dir_fd)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                    return False
                os.fchmod(fd, 0o600)
                os.write(fd, data)
                return True
            finally:
                os.close(fd)
        finally:
            os.close(dir_fd)
    finally:
        os.close(root_fd)
