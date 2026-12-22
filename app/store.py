"""JSON-file backed case store with a thread-safe in-memory index.

Persists CaseRecord objects so case state survives process restarts; the
authoritative event trail lives in the audit log.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from . import config
from .models import CaseRecord, CaseStatus, utcnow

_LOCK = threading.Lock()


class CaseStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.CASE_STORE_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._cases: dict[str, CaseRecord] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            data = json.loads(self.path.read_text())
            for case_id, raw in data.items():
                self._cases[case_id] = CaseRecord.model_validate(raw)

    def _flush(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {k: v.model_dump(mode="json") for k, v in self._cases.items()},
                indent=2,
            )
        )
        tmp.replace(self.path)

    def create(self, case: CaseRecord) -> CaseRecord:
        with _LOCK:
            if case.case_id in self._cases:
                raise ValueError(f"case {case.case_id} already exists")
            self._cases[case.case_id] = case
            self._flush()
            return case

    def get(self, case_id: str) -> Optional[CaseRecord]:
        return self._cases.get(case_id)

    def save(self, case: CaseRecord) -> CaseRecord:
        with _LOCK:
            case.updated_at = utcnow()
            self._cases[case.case_id] = case
            self._flush()
            return case

    def list(self, status: CaseStatus | None = None) -> list[CaseRecord]:
        cases = list(self._cases.values())
        if status is not None:
            cases = [c for c in cases if c.status == status]
        return sorted(cases, key=lambda c: c.created_at)

    def review_queue(self) -> list[CaseRecord]:
        return self.list(status=CaseStatus.AWAITING_REVIEW)
