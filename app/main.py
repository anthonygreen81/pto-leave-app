from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Literal, Optional, Tuple
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.rules import LeaveRequest, validate_leave_request

app = FastAPI(title="TSC Apparel PTO Backend Demo", version="0.1.0")


@dataclass
class EmployeeRecord:
    employee_id: str
    name: str
    department: str
    balance_days: float
    booked_ranges: List[Tuple[date, date]]


@dataclass
class StoredLeaveRequest:
    request_id: str
    employee_id: str
    start_date: date
    end_date: date
    units: float
    idempotency_key: str
    status: Literal["pending", "approved", "rejected"]
    decision_note: Optional[str] = None


EMPLOYEES: Dict[str, EmployeeRecord] = {
    "emp-1": EmployeeRecord(
        employee_id="emp-1",
        name="Maya Patel",
        department="Apparel Ops",
        balance_days=12.0,
        booked_ranges=[(date(2026, 2, 10), date(2026, 2, 12))],
    ),
    "emp-2": EmployeeRecord(
        employee_id="emp-2",
        name="Carlos Rivera",
        department="Sourcing",
        balance_days=8.5,
        booked_ranges=[(date(2026, 1, 20), date(2026, 1, 20))],
    ),
    "emp-3": EmployeeRecord(
        employee_id="emp-3",
        name="Hannah Brooks",
        department="QA & Compliance",
        balance_days=5.0,
        booked_ranges=[],
    ),
}

REQUESTS_BY_ID: Dict[str, StoredLeaveRequest] = {}
IDEMPOTENCY_INDEX: Dict[Tuple[str, str], str] = {}


class CreateLeaveRequestPayload(BaseModel):
    employee_id: str = Field(..., min_length=1)
    start_date: date
    end_date: date
    units: float
    idempotency_key: str = Field(..., min_length=1)


class DecisionPayload(BaseModel):
    decision: Literal["approve", "reject"]
    note: Optional[str] = None


def _serialize_request(req: StoredLeaveRequest) -> dict:
    return {
        "request_id": req.request_id,
        "employee_id": req.employee_id,
        "start_date": req.start_date.isoformat(),
        "end_date": req.end_date.isoformat(),
        "units": req.units,
        "idempotency_key": req.idempotency_key,
        "status": req.status,
        "decision_note": req.decision_note,
    }


@app.get("/employees")
def list_employees() -> dict:
    items = []
    for emp in EMPLOYEES.values():
        emp_requests = [
            _serialize_request(r)
            for r in REQUESTS_BY_ID.values()
            if r.employee_id == emp.employee_id
        ]
        items.append(
            {
                "employee_id": emp.employee_id,
                "name": emp.name,
                "department": emp.department,
                "balance_days": emp.balance_days,
                "booked_ranges": [
                    {"start_date": s.isoformat(), "end_date": e.isoformat()}
                    for s, e in emp.booked_ranges
                ],
                "requests": emp_requests,
            }
        )
    return {"employees": items}


@app.post("/leave-requests", status_code=201)
def create_leave_request(payload: CreateLeaveRequestPayload) -> dict:
    emp = EMPLOYEES.get(payload.employee_id)
    if not emp:
        raise HTTPException(status_code=404, detail="employee_not_found")

    idem_key = (payload.employee_id, payload.idempotency_key)
    existing_id = IDEMPOTENCY_INDEX.get(idem_key)
    if existing_id:
        existing = REQUESTS_BY_ID[existing_id]
        return {
            "idempotent_replay": True,
            "request": _serialize_request(existing),
        }

    active_ranges = list(emp.booked_ranges)
    for r in REQUESTS_BY_ID.values():
        if r.employee_id == emp.employee_id and r.status == "pending":
            active_ranges.append((r.start_date, r.end_date))

    rule_req = LeaveRequest(
        employee_id=payload.employee_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        units=payload.units,
        idempotency_key=payload.idempotency_key,
    )
    is_valid, reason = validate_leave_request(
        req=rule_req,
        existing_ranges=active_ranges,
        available_balance=emp.balance_days,
    )
    if not is_valid:
        raise HTTPException(status_code=400, detail=reason)

    request_id = f"req-{uuid4().hex[:8]}"
    record = StoredLeaveRequest(
        request_id=request_id,
        employee_id=payload.employee_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        units=payload.units,
        idempotency_key=payload.idempotency_key,
        status="pending",
    )
    REQUESTS_BY_ID[request_id] = record
    IDEMPOTENCY_INDEX[idem_key] = request_id

    return {
        "idempotent_replay": False,
        "request": _serialize_request(record),
    }


@app.post("/leave-requests/{request_id}/decision")
def decide_leave_request(request_id: str, payload: DecisionPayload) -> dict:
    record = REQUESTS_BY_ID.get(request_id)
    if not record:
        raise HTTPException(status_code=404, detail="request_not_found")

    if record.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"request_already_{record.status}",
        )

    emp = EMPLOYEES[record.employee_id]

    if payload.decision == "approve":
        if record.units > emp.balance_days:
            raise HTTPException(
                status_code=409, detail="insufficient_balance_at_approval"
            )
        emp.balance_days = round(emp.balance_days - record.units, 2)
        emp.booked_ranges.append((record.start_date, record.end_date))
        record.status = "approved"
    else:
        record.status = "rejected"

    record.decision_note = payload.note

    return {
        "request": _serialize_request(record),
        "remaining_balance_days": emp.balance_days,
    }
