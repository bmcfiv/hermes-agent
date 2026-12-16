"""Hold cron dispatch until required mounts are present (opt-in, bounded).

Some hosts keep job data on a volume that comes back a little after the gateway does: a disk image
re-attached by a login agent, a network share, an external drive. After a logout/login or reboot the
gateway's first ticks used to fire every due script job against an empty mount point, and each one
failed ("unable to open database file", "Permission denied") until the volume returned.

Opt-in config (stock behaviour unchanged when unset)::

    cron:
      wait_for_mounts: [/Volumes/Data]        # every path must be a mount point before dispatch
      wait_for_mounts_max_seconds: 600         # longest hold per episode; then dispatch resumes anyway

While any listed path is not a mount point the ticker treats the tick like a drain hold (``can_dispatch``
false): due jobs stay due, one-shots keep their grace (``cron.dispatch_hold``). A hold longer than the cap
releases dispatch (jobs then fail loudly, as before) and logs once; the episode resets when every mount
is present again.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

DEFAULT_MAX_SECONDS = 600.0


def _config() -> tuple[list[str], float]:
    try:
        from hermes_cli.config import cfg_get, load_config

        cfg = load_config()
        paths = cfg_get(cfg, "cron", "wait_for_mounts", default=None) or []
        cap = cfg_get(cfg, "cron", "wait_for_mounts_max_seconds", default=DEFAULT_MAX_SECONDS)
    except Exception:  # boundary: config trouble must never stop cron; the gate stays off
        logger.warning("cron mount gate: config unreadable; gate off", exc_info=True)
        return [], DEFAULT_MAX_SECONDS
    if isinstance(paths, str):
        paths = [paths]
    paths = [os.path.expanduser(str(p)) for p in paths if str(p).strip()]
    try:
        cap = float(cap)
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_SECONDS
    return paths, max(0.0, cap)


class MountGate:
    """Callable ``can_dispatch`` gate: False while a required mount is missing, up to ``max_seconds``."""

    def __init__(self, paths, max_seconds=DEFAULT_MAX_SECONDS, *, ismount=os.path.ismount, clock=time.monotonic):
        self.paths = list(paths)
        self.max_seconds = float(max_seconds)
        self._ismount = ismount
        self._clock = clock
        self._since: Optional[float] = None
        self._released = False

    def missing(self) -> list[str]:
        out = []
        for p in self.paths:
            try:
                if not self._ismount(p):
                    out.append(p)
            except OSError:
                out.append(p)
        return out

    def __call__(self) -> bool:
        gone = self.missing()
        now = self._clock()
        if not gone:
            if self._since is not None:
                logger.info("cron mount gate: %s present after %.0fs; dispatch resumes",
                            ", ".join(self.paths), now - self._since)
            self._since, self._released = None, False
            return True
        if self._since is None:
            self._since = now
            logger.warning("cron mount gate: holding cron dispatch until mounted: %s (up to %.0fs)",
                           ", ".join(gone), self.max_seconds)
        if now - self._since >= self.max_seconds:
            if not self._released:
                self._released = True
                logger.error("cron mount gate: %s still missing after %.0fs; releasing dispatch",
                             ", ".join(gone), now - self._since)
            return True
        return False


def wrap_can_dispatch(can_dispatch: Optional[Callable[[], bool]]) -> Optional[Callable[[], bool]]:
    """Combine the gateway's drain gate with the mount gate; returns ``can_dispatch`` unchanged when off."""
    paths, cap = _config()
    if not paths:
        return can_dispatch
    logger.info("cron mount gate on: %s (max hold %.0fs)", ", ".join(paths), cap)
    return _CombinedGate(can_dispatch, MountGate(paths, cap))


class _CombinedGate:
    """The gateway's drain gate first (it always wins), then the mount gate."""

    def __init__(self, can_dispatch: Optional[Callable[[], bool]], mount_gate: MountGate):
        self.can_dispatch = can_dispatch
        self.mount_gate = mount_gate

    def __call__(self) -> bool:
        if self.can_dispatch is not None and not self.can_dispatch():
            return False
        return self.mount_gate()
