"""Persistent saved-only handoffs for listing drafts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    BrowserCollectionWorker,
    DianxiaomiQueueControl,
    ListingDianxiaomiHandoff,
)


LISTING_HANDOFF_CAPABILITY = "dianxiaomi_listing_handoff_v1"
LISTING_HANDOFF_LEASE = timedelta(minutes=10)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def claim_listing_handoff(
    db: Session, worker_id: str
) -> ListingDianxiaomiHandoff | None:
    worker = db.get(BrowserCollectionWorker, worker_id)
    if worker is None:
        raise ValueError("The Dianxiaomi worker is not registered as a browser collection worker")
    now = datetime.now(timezone.utc)
    heartbeat = worker.last_heartbeat_at
    if heartbeat is None:
        raise ValueError("The Dianxiaomi listing worker is not active")
    heartbeat = _as_utc(heartbeat)
    if now - heartbeat > timedelta(minutes=2):
        raise ValueError("The Dianxiaomi listing worker is not active")
    if LISTING_HANDOFF_CAPABILITY not in (worker.capabilities or []):
        raise ValueError("The browser worker does not advertise Dianxiaomi listing handoff support")
    control = db.get(DianxiaomiQueueControl, 1)
    if control is None or control.is_paused or control.selected_worker_id != worker_id:
        raise ValueError("The Dianxiaomi listing worker is not selected and available")

    expired_rows = list(
        db.scalars(
            select(ListingDianxiaomiHandoff)
            .where(
                ListingDianxiaomiHandoff.status == "CLAIMED",
                or_(
                    ListingDianxiaomiHandoff.lease_expires_at.is_(None),
                    ListingDianxiaomiHandoff.lease_expires_at <= now,
                ),
            )
            .with_for_update(skip_locked=True)
        )
    )
    for expired in expired_rows:
        expired.status = "PENDING"
        expired.worker_id = None
        expired.claimed_at = None
        expired.lease_expires_at = None
        expired.error_message = "Worker lease expired; the handoff returned to pending."

    row = db.scalar(
        select(ListingDianxiaomiHandoff)
        .where(ListingDianxiaomiHandoff.status == "PENDING")
        .order_by(ListingDianxiaomiHandoff.created_at, ListingDianxiaomiHandoff.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        db.commit()
        return None
    row.status = "CLAIMED"
    row.worker_id = worker_id
    row.claimed_at = now
    row.lease_expires_at = now + LISTING_HANDOFF_LEASE
    row.error_message = None
    worker.last_heartbeat_at = now
    db.commit()
    db.refresh(row)
    return row


def update_listing_handoff(
    db: Session,
    row: ListingDianxiaomiHandoff,
    worker_id: str,
    status: str,
    *,
    target: str | None = None,
    save_only: bool | None = None,
    draft_only: bool | None = None,
    publish: bool | None = None,
    external_id: str | None = None,
    error_message: str | None = None,
) -> ListingDianxiaomiHandoff:
    now = datetime.now(timezone.utc)
    if row.status != "CLAIMED" or row.worker_id != worker_id:
        raise ValueError("The listing handoff is not claimed by this worker")
    if row.lease_expires_at is None or _as_utc(row.lease_expires_at) <= now:
        raise ValueError("The listing handoff lease expired before completion")
    if status not in {"SUCCEEDED", "FAILED"}:
        raise ValueError("Listing handoff workers can finish a task as SUCCEEDED or FAILED")
    if status == "SUCCEEDED":
        if target not in {"collection_box", "pending_draft"}:
            raise ValueError("A successful listing handoff must confirm its saved target")
        if save_only is not True or draft_only is not True or publish is not False:
            raise ValueError("A successful listing handoff must confirm save-only draft handling")
        row.target = target
    row.status = status
    row.external_id = external_id[:128] if external_id else None
    row.error_message = error_message[:2000] if error_message else None
    row.lease_expires_at = None
    row.completed_at = now
    db.commit()
    db.refresh(row)
    return row


def serialize_listing_handoff(row: ListingDianxiaomiHandoff) -> dict:
    return {
        "handoff_id": row.id,
        "draft_id": row.draft_id,
        "target": row.target,
        "idempotency_key": row.idempotency_key,
        "payload": row.payload_json,
        "status": row.status,
        "worker_id": row.worker_id,
        "external_id": row.external_id,
        "error_message": row.error_message,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "claimed_at": row.claimed_at,
        "lease_expires_at": row.lease_expires_at,
        "completed_at": row.completed_at,
    }
