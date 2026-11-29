"""Cooperative stop points for the explicitly supervised selected r10 task."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


class OperationalStop(BaseException):
    """Resource/time interruption, never a scientific Adapter terminal."""


_last_check = 0.0


def check_stop(*, force: bool = False) -> None:
    global _last_check
    stop = os.environ.get("M2M_R10_STOP_FILE")
    if not stop:
        return
    now = time.monotonic()
    if force or now - _last_check >= 0.25:
        _last_check = now
        if Path(stop).exists():
            raise OperationalStop("supervisor requested an operational stop")


def phase(name: str, *, stop_allowed: bool = True) -> None:
    destination = os.environ.get("M2M_R10_PHASE_FILE")
    if not destination:
        return
    if stop_allowed:
        check_stop(force=True)
    path = Path(destination)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"phase": name, "monotonic": time.monotonic()}), encoding="utf8")
    os.replace(temporary, path)
