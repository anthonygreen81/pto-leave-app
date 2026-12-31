from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Tuple

DateRange = Tuple[date, date]


@dataclass(frozen=True)
class LeaveRequest:
    employee_id: str
    start_date: date
    end_date: date
    units: float
    idempotency_key: str


def ranges_overlap(
    start_a: date,
    end_a: date,
    start_b: date,
    end_b: date,
) -> bool:
    """Return True if two inclusive [start, end] date ranges share any day."""
    if end_a < start_a or end_b < start_b:
        return False
    return start_a <= end_b and start_b <= end_a


def _is_valid_increment(units: float) -> bool:
    """Allow positive half-day (0.5) and full-day increments."""
    if isinstance(units, bool) or units <= 0:
        return False
    scaled = round(units * 2, 6)
    return abs(scaled - round(scaled)) < 1e-6


def validate_leave_request(
    req: LeaveRequest,
    existing_ranges: Iterable[DateRange],
    available_balance: float,
) -> Tuple[bool, str]:
    """
    Validate a PTO request before writing to PostgreSQL.

    Returns (True, "ok") when valid, or (False, reason) when rejected.
    """
    if not req.employee_id or not req.employee_id.strip():
        return False, "missing_employee_id"

    if not req.idempotency_key or not req.idempotency_key.strip():
        return False, "missing_idempotency_key"

    if req.end_date < req.start_date:
        return False, "invalid_date_range"

    if not _is_valid_increment(req.units):
        return False, "invalid_units_increment"

    if req.units > available_balance:
        return False, "insufficient_balance"

    for existing_start, existing_end in existing_ranges:
        if ranges_overlap(req.start_date, req.end_date, existing_start, existing_end):
            return False, "overlapping_leave_request"

    return True, "ok"
