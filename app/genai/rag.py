"""Policy retrieval (RAG) over the versioned synthetic policy corpus.

A pure-Python TF-IDF index keeps retrieval deterministic and dependency-free
(an embeddings backend can replace `_score` without changing the contract).
Every returned passage carries a full citation: document, version, section
and chunk id. When no chunk clears the minimum similarity threshold the
retriever ABSTAINS explicitly instead of returning weak citations.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Optional

from .. import config
from ..models import PolicyCitation, PolicyFindings
from ..services.policy import PolicyService

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "for",
    "on", "with", "be", "by", "this", "that", "must", "as", "at", "it",
    "its", "when", "where", "if", "not", "any", "all",
}


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOP]


class PolicyRAG:
    def __init__(self, service: PolicyService | None = None):
        self._service = service or PolicyService()
        self._chunks = self._service.chunks()
        self._doc_tokens = [_tokens(c["text"]) for c in self._chunks]
        self._doc_counters = [Counter(t) for t in self._doc_tokens]
        df: Counter = Counter()
        for toks in self._doc_tokens:
            for t in set(toks):
                df[t] += 1
        n = max(len(self._chunks), 1)
        self._idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}

    def _score(self, query_tokens: list[str], idx: int) -> float:
        """Cosine similarity between query and chunk TF-IDF vectors."""
        qc = Counter(query_tokens)
        dc = self._doc_counters[idx]
        dot = sum(qc[t] * self._idf.get(t, 0.0) * dc.get(t, 0) for t in qc)
        qn = math.sqrt(sum((v * self._idf.get(t, 0.0)) ** 2 for t, v in qc.items()))
        dn = math.sqrt(sum((v * self._idf.get(t, 0.0)) ** 2 for t, v in dc.items()))
        if qn == 0 or dn == 0:
            return 0.0
        return dot / (qn * dn)

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> PolicyFindings:
        k = top_k or config.POLICY_RAG_TOP_K
        threshold = config.POLICY_RAG_MIN_SCORE if min_score is None else min_score

        q_tokens = _tokens(query)
        scored = sorted(
            ((self._score(q_tokens, i), i) for i in range(len(self._chunks))),
            key=lambda x: x[0],
            reverse=True,
        )
        citations = [
            PolicyCitation(
                doc_id=self._chunks[i]["doc_id"],
                version=self._chunks[i]["version"],
                section=self._chunks[i]["section"],
                chunk_id=self._chunks[i]["chunk_id"],
                passage=self._chunks[i]["text"],
                score=round(s, 4),
            )
            for s, i in scored[:k]
            if s >= threshold
        ]

        if not citations:
            return PolicyFindings(
                citations=[],
                abstained=True,
                abstain_reason=(
                    "No policy passage met the minimum relevance threshold "
                    f"({threshold}); abstaining per POL-REV-004 S3."
                ),
                query=query,
            )
        return PolicyFindings(citations=citations, abstained=False, query=query)
