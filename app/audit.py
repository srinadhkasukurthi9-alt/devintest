"""Append-only, hash-chained audit log.

Every consequential event (intake, evidence collection, report generation,
review request, analyst disposition, routing) is recorded as an immutable
JSONL event whose hash chains to the previous event, making tampering
detectable via `verify_chain()`.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Optional

from . import config
from .models import AuditEvent, new_id, utcnow

_LOCK = threading.Lock()


def _canonical(event: AuditEvent) -> str:
    payload = event.model_dump(mode="json", exclude={"hash"})
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _hash(event: AuditEvent) -> str:
    return hashlib.sha256(_canonical(event).encode()).hexdigest()


class AuditLog:
    """JSONL append-only audit writer/reader bound to a file path."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.AUDIT_LOG_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "GENESIS"
        last = ""
        with self.path.open() as f:
            for line in f:
                line = line.strip()
                if line:
                    last = line
        if not last:
            return "GENESIS"
        return json.loads(last).get("hash", "GENESIS")

    def record(
        self,
        case_id: str,
        actor: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        with _LOCK:
            event = AuditEvent(
                event_id=new_id("EVT"),
                ts=utcnow(),
                case_id=case_id,
                actor=actor,
                event_type=event_type,
                payload=payload or {},
                prev_hash=self._last_hash(),
            )
            event.hash = _hash(event)
            with self.path.open("a") as f:
                f.write(event.model_dump_json() + "\n")
            return event

    def read_all(self) -> list[AuditEvent]:
        if not self.path.exists():
            return []
        events = []
        with self.path.open() as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(AuditEvent.model_validate_json(line))
        return events

    def for_case(self, case_id: str) -> list[AuditEvent]:
        return [e for e in self.read_all() if e.case_id == case_id]

    def verify_chain(self) -> bool:
        prev = "GENESIS"
        for e in self.read_all():
            if e.prev_hash != prev or _hash(e) != e.hash:
                return False
            prev = e.hash
        return True
