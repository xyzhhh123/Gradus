"""Pytest process isolation for the desktop agent's injected environment."""

from __future__ import annotations

import os
import re

_CODEX_GIT_CONFIG = re.compile(r"GIT_CONFIG_(?:KEY|VALUE)_\d+$")


def pytest_sessionstart(session) -> None:
    """Drop Codex's per-command Git credentials before running offline tests.

    Codex injects ``GIT_CONFIG_COUNT/KEY_N/VALUE_N``. Some entries legitimately
    have empty values. On Windows, clearing and restoring ``os.environ`` in a
    test can restore the Python mapping but not the native environment block,
    leaving Git with a COUNT but no corresponding VALUE. Tests must not depend
    on the desktop app's credential injection, so remove that complete group.
    """
    injected = [
        key
        for key in os.environ
        if key == "GIT_CONFIG_COUNT" or _CODEX_GIT_CONFIG.fullmatch(key)
    ]
    for key in injected:
        os.environ.pop(key, None)
