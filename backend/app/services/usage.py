"""Append-only usage ledger and monthly workspace totals.

The ledger measures work in minutes. It does not set a price. Pricing comes
after cost per source minute is measured (recap section 9.6, D4).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import utcnow
from ..models import UsageLedger


def record_usage(
    db: Session,
    *,
    workspace_id: str,
    kind: str,
    quantity: float,
    unit: str = "minute",
    project_id: str | None = None,
    job_id: str | None = None,
    unit_cost: float | None = None,
    note: str | None = None,
    metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> UsageLedger:
    """Append one usage row. A zero quantity is not recorded."""
    row = UsageLedger(
        workspace_id=workspace_id,
        project_id=project_id,
        job_id=job_id,
        kind=kind,
        quantity=max(0.0, float(quantity)),
        unit=unit,
        unit_cost=unit_cost,
        estimated_cost=round(quantity * unit_cost, 6) if unit_cost is not None else None,
        note=(note or None),
        metadata_json=json.dumps(metadata or {}, sort_keys=True),
    )
    db.add(row)
    if commit:
        db.commit()
    return row


def _month_start(moment: datetime) -> datetime:
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def monthly_minutes(db: Session, workspace_id: str, now: datetime | None = None) -> float:
    moment = now or utcnow()
    start = _month_start(moment)
    rows = list(
        db.scalars(
            select(UsageLedger).where(
                UsageLedger.workspace_id == workspace_id,
                UsageLedger.created_at >= start,
                UsageLedger.unit == "minute",
                UsageLedger.kind == "source_minute",
            )
        )
    )
    return round(sum(float(row.quantity) for row in rows), 3)


def summary(db: Session, workspace_id: str) -> dict[str, Any]:
    settings = get_settings()
    now = utcnow()
    start = _month_start(now)
    rows = list(
        db.scalars(
            select(UsageLedger)
            .where(UsageLedger.workspace_id == workspace_id, UsageLedger.created_at >= start)
            .order_by(UsageLedger.created_at.desc())
        )
    )
    by_kind: dict[str, float] = {}
    for row in rows:
        by_kind[row.kind] = round(by_kind.get(row.kind, 0.0) + float(row.quantity), 3)
    minutes = monthly_minutes(db, workspace_id, now)
    cap = settings.workspace_monthly_minutes_cap
    return {
        "month": start.strftime("%Y-%m"),
        "source_minutes": minutes,
        "monthly_cap_minutes": cap or None,
        "remaining_minutes": round(max(0.0, cap - minutes), 3) if cap else None,
        "by_kind": by_kind,
        "entries": len(rows),
        "note": (
            "Klippd has no price yet. These numbers measure cost so the price can be set later."
            if not cap
            else "Klippd has no price yet. The monthly cap limits source minutes per workspace."
        ),
    }


def check_cap(db: Session, workspace_id: str, additional_minutes: float = 0.0) -> None:
    """Raise a clear error when a workspace reaches its monthly source-minute cap."""
    cap = get_settings().workspace_monthly_minutes_cap
    if not cap:
        return
    used = monthly_minutes(db, workspace_id)
    if used + additional_minutes > cap:
        from ..errors import ApiError

        raise ApiError(
            429,
            "usage_cap_reached",
            f"This workspace reached its {cap} source minutes for this month. "
            "The cap resets on the 1st.",
            {"used_minutes": used, "cap_minutes": cap},
        )
