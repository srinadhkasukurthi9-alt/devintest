"""Read-only evidence services.

Each service loads synthetic fixture data and exposes typed lookups that the
investigation agents call as approved tools. Services never mutate state -
they only read. Every result carries a stable source_id that flows into
reports and the audit trail.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .. import config
from ..models import (
    AuthEvidence,
    AuthStatus,
    DeviceEvidence,
    DeviceStatus,
    DisputeHistoryEntry,
    HistoryEvidence,
    TransactionEvidence,
    TransactionRecord,
)


def _load(path: Path):
    return json.loads(path.read_text())


class TransactionService:
    """Read-only access to the transaction ledger (synthetic)."""

    def __init__(self, fixture: Path | None = None):
        rows = _load(fixture or config.FIXTURE_DIR / "transactions.json")
        self._txns: dict[str, TransactionRecord] = {
            r["transaction_id"]: TransactionRecord.model_validate(r) for r in rows
        }

    def get_transaction(self, transaction_id: str) -> TransactionEvidence:
        txn = self._txns.get(transaction_id)
        short = transaction_id.removeprefix("TXN-")
        return TransactionEvidence(
            found=txn is not None,
            transaction=txn,
            source_id=f"EVD-TXN-{short}",
        )

    def find_duplicates(self, txn: TransactionRecord) -> list[TransactionRecord]:
        """Other settled transactions with same customer/merchant/amount/channel
        within a 24h window - used for duplicate-payment detection."""
        from datetime import datetime

        if txn.status != "settled":
            return []  # an unsettled disputed txn can't form a confirmed pair
        t0 = datetime.fromisoformat(txn.timestamp)
        matches = []
        for other in self._txns.values():
            if other.transaction_id == txn.transaction_id:
                continue
            if (
                other.customer_id == txn.customer_id
                and other.merchant == txn.merchant
                and other.amount == txn.amount
                and other.currency == txn.currency
                and other.channel == txn.channel
                and other.status == "settled"
            ):
                dt = abs((datetime.fromisoformat(other.timestamp) - t0).total_seconds())
                if dt <= 24 * 3600:
                    matches.append(other)
        return matches


class DeviceService:
    """Read-only device recognition checks."""

    def __init__(self, fixture: Path | None = None):
        self._devices = _load(fixture or config.FIXTURE_DIR / "devices.json")

    def check_device(
        self, customer_id: str, fingerprint: Optional[str]
    ) -> DeviceEvidence:
        known = self._devices.get(customer_id, [])
        source_id = f"EVD-DEV-{customer_id}"
        if not fingerprint:
            return DeviceEvidence(
                status=DeviceStatus.unknown,
                fingerprint=None,
                detail="No device fingerprint associated with the transaction",
                source_id=source_id,
            )
        match = next((d for d in known if d["fingerprint"] == fingerprint), None)
        if match:
            return DeviceEvidence(
                status=DeviceStatus.recognized,
                fingerprint=fingerprint,
                detail=f"Device matches registered device: {match['label']}",
                source_id=source_id,
            )
        return DeviceEvidence(
            status=DeviceStatus.unrecognized,
            fingerprint=fingerprint,
            detail="Device fingerprint not registered to this customer",
            source_id=source_id,
        )


class AuthService:
    """Read-only login/authentication evidence."""

    def __init__(self, fixture: Path | None = None):
        self._auth = _load(fixture or config.FIXTURE_DIR / "auth_events.json")

    def get_auth_evidence(self, transaction_id: str) -> AuthEvidence:
        source_id = f"EVD-AUTH-{transaction_id.removeprefix('TXN-')}"
        rec = self._auth.get(transaction_id)
        if not rec:
            return AuthEvidence(
                status=AuthStatus.unavailable,
                detail="No authentication evidence available",
                source_id=source_id,
            )
        return AuthEvidence(
            status=AuthStatus(rec["status"]),
            method=rec.get("method"),
            events=rec.get("events", []),
            detail=rec.get("detail", ""),
            source_id=source_id,
        )


class HistoryService:
    """Read-only customer dispute history and verified confirmations."""

    def __init__(self, fixture: Path | None = None):
        self._history = _load(fixture or config.FIXTURE_DIR / "history.json")

    def get_history(self, customer_id: str) -> HistoryEvidence:
        rec = self._history.get(customer_id, {"prior_disputes": []})
        return HistoryEvidence(
            customer_id=customer_id,
            prior_disputes=[
                DisputeHistoryEntry.model_validate(d)
                for d in rec.get("prior_disputes", [])
            ],
            source_id=f"EVD-HIST-{customer_id}",
        )

    def get_verified_confirmations(self, customer_id: str) -> list[dict]:
        rec = self._history.get(customer_id, {})
        return rec.get("verified_confirmations", [])
