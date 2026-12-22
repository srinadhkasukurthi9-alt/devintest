"""Read-only access to the synthetic policy corpus.

Policies are versioned documents split into chunks; each chunk carries a
stable citation reference (doc_id / version / section / chunk_id).
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import config


class PolicyService:
    def __init__(self, fixture: Path | None = None):
        docs = json.loads(
            (fixture or config.FIXTURE_DIR / "policies.json").read_text()
        )
        self._docs = docs
        self._chunks: list[dict] = []
        for doc in docs:
            for ch in doc["chunks"]:
                self._chunks.append(
                    {
                        "doc_id": doc["doc_id"],
                        "title": doc["title"],
                        "version": doc["version"],
                        "section": ch["section"],
                        "chunk_id": ch["chunk_id"],
                        "text": ch["text"],
                    }
                )

    def chunks(self) -> list[dict]:
        return list(self._chunks)

    def documents(self) -> list[dict]:
        return [
            {
                "doc_id": d["doc_id"],
                "title": d["title"],
                "version": d["version"],
                "effective_date": d["effective_date"],
                "chunk_count": len(d["chunks"]),
            }
            for d in self._docs
        ]
