"""Request bodies for the JSON API."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    user_id: str
    pin: str
    tablet_id: Optional[str] = None


class ClaimCreate(BaseModel):
    id: str
    operator_id: str
    machine_id: str
    start_ts: int
    end_ts: Optional[int] = None
    source_stop_ids: list[str] = Field(default_factory=list)
    reason_version: str
    reason_code: str
    subreason_code: Optional[str] = None
    comment: Optional[str] = None
    part_number: Optional[str] = None
    captured_at: Optional[int] = None
    capture_mode: str = "online"


class SyncRequest(BaseModel):
    events: list[dict]


class WithdrawRequest(BaseModel):
    operator_id: str


class ResolveRequest(BaseModel):
    claim_id: Optional[str] = None
    reason: Optional[str] = None
    reason_version: Optional[str] = None
    reason_code: Optional[str] = None
    subreason_code: Optional[str] = None
    comment: Optional[str] = None
    part_number: Optional[str] = None


class SplitRequest(BaseModel):
    at_ts: Optional[int] = None
    at_ist: Optional[str] = None
    reason: Optional[str] = None


class MergeRequest(BaseModel):
    segment_ids: list[str]
    reason: Optional[str] = None


class SignoffRequest(BaseModel):
    business_date: str
    shift: str


class IngestStop(BaseModel):
    stop_id: str
    machine: str
    start: str
    end: Optional[str] = None


class IngestRequest(BaseModel):
    stops: list[IngestStop]
