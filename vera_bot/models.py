"""
Pydantic request/response models for all 5 Vera bot endpoints.
"""
from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field


# ─────────────────────────────────────────────────────────────
# POST /v1/context
# ─────────────────────────────────────────────────────────────

class ContextPushRequest(BaseModel):
    scope: str                          # "category" | "merchant" | "customer" | "trigger"
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: str


class ContextPushResponse(BaseModel):
    accepted: bool
    ack_id: Optional[str] = None
    stored_at: Optional[str] = None
    reason: Optional[str] = None
    current_version: Optional[int] = None
    details: Optional[str] = None


# ─────────────────────────────────────────────────────────────
# POST /v1/tick
# ─────────────────────────────────────────────────────────────

class TickRequest(BaseModel):
    now: str
    available_triggers: list[str] = Field(default_factory=list)


class TickAction(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str] = None
    send_as: str                        # "vera" | "merchant_on_behalf"
    trigger_id: str
    template_name: str
    template_params: list[str]
    body: str
    cta: str                            # "open_ended" | "binary_yes_no" | "binary_confirm_cancel" | "multi_choice_slot" | "none"
    suppression_key: str
    rationale: str


class TickResponse(BaseModel):
    actions: list[TickAction] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────
# POST /v1/reply
# ─────────────────────────────────────────────────────────────

class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    from_role: str                      # "merchant" | "customer"
    message: str
    received_at: str
    turn_number: int


class ReplyResponse(BaseModel):
    action: str                         # "send" | "wait" | "end"
    body: Optional[str] = None
    cta: Optional[str] = None
    rationale: str
    wait_seconds: Optional[int] = None


# ─────────────────────────────────────────────────────────────
# GET /v1/healthz
# ─────────────────────────────────────────────────────────────

class HealthzResponse(BaseModel):
    status: str
    uptime_seconds: int
    contexts_loaded: dict[str, int]


# ─────────────────────────────────────────────────────────────
# GET /v1/metadata
# ─────────────────────────────────────────────────────────────

class MetadataResponse(BaseModel):
    team_name: str
    team_members: list[str]
    model: str
    approach: str
    contact_email: str
    version: str
    submitted_at: str
