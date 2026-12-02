"""Server-side undo entries for destructive web actions (1.4 C).

:class:`UndoStore` keeps the last :data:`UNDO_MAX` entries for :data:`UNDO_TTL` seconds. An entry is an async (or
sync) ``restore()`` callable; ``POST /api/undo/{token}`` (see :func:`sme_sim_common.web.make_base_app`) runs the
entry and drops it once it succeeded or raised :class:`UndoConflict` (the entry no longer applies, 409); any other
failure keeps the token for a retry (sme-sim-common#44). An unknown, used or expired token is 404. Its dict result
is merged into the response.

The store holds unmasked configuration text: tokens are random (``secrets.token_urlsafe``) and entries never leave
the server; responses carry only the token under the field name ``undo``.
"""

from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from typing import Any, Callable, Optional, Tuple

#: Seconds an undo entry stays valid on the server (the web UI offers it for a shorter time).
UNDO_TTL = 120.0
#: Entries kept at most; the oldest is dropped first.
UNDO_MAX = 20


class UndoConflict(Exception):
    """The undo entry exists but can no longer be applied (the state changed since); the route answers 409."""


class UndoStore:
    """Token -> restore callable, bounded by age (``ttl``) and count (``max_entries``)."""

    def __init__(self, ttl: float = UNDO_TTL, max_entries: int = UNDO_MAX,
                 clock: Callable[[], float] = time.monotonic):
        self.ttl = float(ttl)
        self.max_entries = int(max_entries)
        self._clock = clock
        self._entries: "OrderedDict[str, Tuple[float, str, Callable[[], Any]]]" = OrderedDict()

    def _prune(self) -> None:
        now = self._clock()
        for tok in [t for t, (born, _, _) in self._entries.items() if now - born > self.ttl]:
            del self._entries[tok]
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def put(self, restore: Callable[[], Any], what: str = "") -> str:
        """Store ``restore`` (sync or async, returns ``None`` or a dict for the response) and return its token."""
        tok = secrets.token_urlsafe(12)
        self._entries[tok] = (self._clock(), what, restore)
        self._prune()
        return tok

    def take(self, token: str) -> Optional[Tuple[str, Callable[[], Any]]]:
        """Remove and return ``(what, restore)``; ``None`` when the token is unknown, used or expired."""
        self._prune()
        entry = self._entries.pop(token, None)
        return None if entry is None else (entry[1], entry[2])

    def peek(self, token: str) -> Optional[Tuple[str, Callable[[], Any]]]:
        """Return ``(what, restore)`` without removing it; ``None`` when the token is unknown, used or expired."""
        self._prune()
        entry = self._entries.get(token)
        return None if entry is None else (entry[1], entry[2])

    def discard(self, token: str) -> None:
        self._entries.pop(token, None)

    def __len__(self) -> int:
        self._prune()
        return len(self._entries)

    def __contains__(self, token: object) -> bool:
        self._prune()
        return token in self._entries
