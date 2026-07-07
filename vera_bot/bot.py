"""
Vera Bot — magicpin AI Challenge
FastAPI server implementing all 5 required endpoints.

Run:
    uvicorn bot:app --host 0.0.0.0 --port 8080 --reload

Or:
    python bot.py
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse

from context_store import ContextStore
from models import (
    ContextPushRequest, ContextPushResponse,
    TickRequest, TickResponse, TickAction,
    ReplyRequest, ReplyResponse,
    HealthzResponse, MetadataResponse,
)
from composer import compose_message, compose_reply
from reply_handler import (
    classify_message,
    auto_reply_response,
    hard_no_response,
    hostile_response,
    oos_response,
)

# ─────────────────────────────────────────────────────────────
# Setup
# ─────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vera_bot")

app = FastAPI(title="Vera Bot", version="1.0.0", description="magicpin merchant AI assistant")

START_TIME = time.time()
store = ContextStore()

# Track which conversations have already triggered "auto_replied_once" state
_auto_reply_once_sent: set[str] = set()


# ─────────────────────────────────────────────────────────────
# GET /v1/healthz
# ─────────────────────────────────────────────────────────────

@app.get("/v1/healthz", response_model=HealthzResponse)
async def healthz():
    return HealthzResponse(
        status="ok",
        uptime_seconds=int(time.time() - START_TIME),
        contexts_loaded=store.counts(),
    )


# ─────────────────────────────────────────────────────────────
# GET /v1/metadata
# ─────────────────────────────────────────────────────────────

@app.get("/v1/metadata", response_model=MetadataResponse)
async def metadata():
    return MetadataResponse(
        team_name="magicpin",
        team_members=["vera@magicpin.com"],
        model="gemini-2.0-flash",
        approach=(
            "Trigger-kind router with 20+ specialised prompt templates. "
            "Gemini LLM composer (temperature=0) + post-LLM validator. "
            "Auto-reply detection, intent state machine, suppression registry."
        ),
        contact_email="vera@magicpin.com",
        version="1.0.0",
        submitted_at="2026-07-07T05:00:00Z",
    )


# ─────────────────────────────────────────────────────────────
# POST /v1/context
# ─────────────────────────────────────────────────────────────

VALID_SCOPES = {"category", "merchant", "customer", "trigger"}


@app.post("/v1/context", response_model=ContextPushResponse)
async def push_context(body: ContextPushRequest):
    if body.scope not in VALID_SCOPES:
        return ContextPushResponse(
            accepted=False,
            reason="invalid_scope",
            details=f"scope must be one of {VALID_SCOPES}",
        )

    result = store.push(body.scope, body.context_id, body.version, body.payload)

    if result == "accepted":
        logger.info("Context stored: %s/%s v%d", body.scope, body.context_id, body.version)
        return ContextPushResponse(
            accepted=True,
            ack_id=f"ack_{body.context_id}_v{body.version}",
            stored_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        )
    elif result == "stale_version":
        current_ver = store.get_version(body.scope, body.context_id)
        return ContextPushResponse(
            accepted=False,
            reason="stale_version",
            current_version=current_ver,
        )
    else:
        return ContextPushResponse(
            accepted=False,
            reason="invalid_scope",
            details=result,
        )


# ─────────────────────────────────────────────────────────────
# POST /v1/tick
# ─────────────────────────────────────────────────────────────

@app.post("/v1/tick", response_model=TickResponse)
async def tick(body: TickRequest):
    actions: list[TickAction] = []

    for trg_id in body.available_triggers:
        # Load trigger
        trg = store.get("trigger", trg_id)
        if not trg:
            logger.warning("Trigger not found in store: %s", trg_id)
            continue

        suppression_key = trg.get("suppression_key", f"trg:{trg_id}")

        # Skip if suppressed
        if store.is_suppressed(suppression_key):
            logger.debug("Trigger %s suppressed (key=%s)", trg_id, suppression_key)
            continue

        # Skip expired triggers
        expires_at_str = trg.get("expires_at")
        if expires_at_str:
            try:
                expires_at = datetime.fromisoformat(expires_at_str.replace("Z", "+00:00"))
                now_dt = datetime.fromisoformat(body.now.replace("Z", "+00:00"))
                if now_dt > expires_at:
                    logger.info("Trigger %s expired", trg_id)
                    continue
            except Exception:
                pass

        merchant_id = trg.get("merchant_id")
        customer_id = trg.get("customer_id")

        if not merchant_id:
            logger.warning("Trigger %s has no merchant_id", trg_id)
            continue

        # Load merchant
        merchant = store.get("merchant", merchant_id)
        if not merchant:
            logger.warning("Merchant not found: %s", merchant_id)
            continue

        # Load category
        cat_slug = merchant.get("category_slug")
        category = store.get("category", cat_slug) if cat_slug else None
        if not category:
            logger.warning("Category not found: %s for merchant %s", cat_slug, merchant_id)
            continue

        # Load customer if present
        customer = store.get("customer", customer_id) if customer_id else None

        # Check if there's already an active conversation for this merchant/trigger
        # to avoid starting duplicate conversations
        conv_id = f"conv_{merchant_id}_{trg_id}"
        if store.is_conversation_ended(conv_id):
            logger.info("Conversation %s already ended — skipping", conv_id)
            continue

        # Get conversation history
        conv_turns = store.get_turns(conv_id)

        # Compose the message
        try:
            result = compose_message(
                trigger=trg,
                merchant=merchant,
                category=category,
                customer=customer,
                conversation_turns=conv_turns,
                previous_bodies=[t["body"] for t in conv_turns if t["from"] == "vera"],
            )
        except Exception as exc:
            logger.error("compose_message failed for %s: %s", trg_id, exc)
            continue

        body_text = result.get("body", "")
        if not body_text:
            logger.warning("Empty body for trigger %s — skipping", trg_id)
            continue

        # Store in conversation history
        store.add_turn(conv_id, "vera", body_text)
        store.set_conv_meta(conv_id, {
            "merchant_id": merchant_id,
            "customer_id": customer_id,
            "trigger_id": trg_id,
        })

        # Register suppression
        store.suppress(suppression_key)

        # Build template params (3 representative values)
        name = (
            merchant.get("identity", {}).get("owner_first_name")
            or merchant.get("identity", {}).get("name", "")
        )
        template_params = [
            name,
            trg.get("kind", "update"),
            body_text[:80] + "..." if len(body_text) > 80 else body_text,
        ]

        action = TickAction(
            conversation_id=conv_id,
            merchant_id=merchant_id,
            customer_id=customer_id,
            send_as=result.get("send_as", "vera"),
            trigger_id=trg_id,
            template_name=f"vera_{trg.get('kind', 'generic')}_v1",
            template_params=template_params,
            body=body_text,
            cta=result.get("cta", "open_ended"),
            suppression_key=suppression_key,
            rationale=result.get("rationale", ""),
        )
        actions.append(action)

        # Limit to 20 actions per tick (per spec)
        if len(actions) >= 20:
            break

    logger.info("Tick processed: %d actions from %d triggers", len(actions), len(body.available_triggers))
    return TickResponse(actions=actions)


# ─────────────────────────────────────────────────────────────
# POST /v1/reply
# ─────────────────────────────────────────────────────────────

@app.post("/v1/reply", response_model=ReplyResponse)
async def reply(body: ReplyRequest):
    conv_id = body.conversation_id
    merchant_id = body.merchant_id
    customer_id = body.customer_id
    message = body.message.strip()

    # If conversation already ended — ignore gracefully
    if store.is_conversation_ended(conv_id):
        logger.info("Reply received for ended conversation %s — ignoring", conv_id)
        return ReplyResponse(
            action="end",
            rationale="Conversation already ended; ignoring further messages.",
        )

    # Store incoming turn
    role = body.from_role or "merchant"
    store.add_turn(conv_id, role, message)

    # Load contexts
    meta = store.get_conv_meta(conv_id)
    mid = merchant_id or meta.get("merchant_id")
    cid = customer_id or meta.get("customer_id")
    trg_id = meta.get("trigger_id")

    merchant: Optional[dict] = store.get("merchant", mid) if mid else None
    category: Optional[dict] = None
    if merchant:
        cat_slug = merchant.get("category_slug")
        category = store.get("category", cat_slug) if cat_slug else None
    customer: Optional[dict] = store.get("customer", cid) if cid else None
    trigger: Optional[dict] = store.get("trigger", trg_id) if trg_id else None

    # Count consecutive identical merchant messages (auto-reply signal)
    consecutive_same = store.count_consecutive_identical_merchant_replies(conv_id)

    # Classify the message
    msg_class = classify_message(message, prev_messages_same=max(0, consecutive_same - 1))
    logger.info("Reply [conv=%s turn=%d class=%s]: %.60s", conv_id, body.turn_number, msg_class, message)

    # ── Handle non-LLM cases ──────────────────────────────────

    if msg_class == "auto_reply":
        already_sent_once = conv_id in _auto_reply_once_sent
        resp_dict = auto_reply_response(
            consecutive_count=consecutive_same,
            conv_state="auto_replied_once" if already_sent_once else "first",
        )
        if resp_dict["action"] == "send":
            _auto_reply_once_sent.add(conv_id)
            store.add_turn(conv_id, "vera", resp_dict["body"])
        elif resp_dict["action"] in ("wait", "end"):
            store.set_conv_state(conv_id, "ended" if resp_dict["action"] == "end" else "waiting")
        return ReplyResponse(**resp_dict)

    if msg_class == "hostile":
        store.set_conv_state(conv_id, "ended")
        resp_dict = hostile_response()
        return ReplyResponse(**resp_dict)

    if msg_class == "hard_no":
        resp_dict = hard_no_response()
        # Record the closing send, then end
        store.add_turn(conv_id, "vera", resp_dict.get("body", ""))
        store.set_conv_state(conv_id, "ended")
        return ReplyResponse(**resp_dict)

    if msg_class == "oos":
        # Redirect — don't end conversation
        trg_kind = trigger.get("kind", "") if trigger else ""
        resp_dict = oos_response(message, original_topic=trg_kind.replace("_", " "))
        store.add_turn(conv_id, "vera", resp_dict.get("body", ""))
        return ReplyResponse(**resp_dict)

    # ── LLM path for engaged / intent_yes ────────────────────

    # Update state if intent transition
    if msg_class == "intent_yes":
        store.set_conv_state(conv_id, "actioning")

    conv_turns = store.get_turns(conv_id)
    prev_bodies = [t["body"] for t in conv_turns if t["from"] == "vera"]

    # Fallback if no merchant context available
    if not merchant or not category:
        logger.warning("Missing merchant/category for conv %s — generic reply", conv_id)
        return ReplyResponse(
            action="send",
            body="Samajh gayi! Aapki request process kar rahi hoon. Kya aap ek second wait kar sakte hain?",
            cta="open_ended",
            rationale="Missing merchant context; generic acknowledgment.",
        )

    try:
        result = compose_reply(
            merchant_message=message,
            message_class=msg_class,
            conversation_turns=conv_turns,
            merchant=merchant,
            category=category,
            trigger=trigger,
            previous_bodies=prev_bodies,
        )
    except Exception as exc:
        logger.error("compose_reply failed for conv %s: %s", conv_id, exc)
        result = {
            "action": "send",
            "body": "Samajh gayi — ek second, main draft kar rahi hoon. Reply YES to confirm.",
            "cta": "binary_yes_no",
            "rationale": f"Error fallback: {str(exc)[:80]}",
        }

    action = result.get("action", "send")

    # Record the reply in history
    if action == "send" and result.get("body"):
        store.add_turn(conv_id, "vera", result["body"])
    elif action == "end":
        store.set_conv_state(conv_id, "ended")

    return ReplyResponse(
        action=action,
        body=result.get("body"),
        cta=result.get("cta"),
        rationale=result.get("rationale", ""),
        wait_seconds=result.get("wait_seconds"),
    )


# ─────────────────────────────────────────────────────────────
# POST /v1/teardown (optional — wipe state)
# ─────────────────────────────────────────────────────────────

@app.post("/v1/teardown")
async def teardown():
    store.wipe()
    _auto_reply_once_sent.clear()
    logger.info("Teardown: all state wiped")
    return {"wiped": True}


# ─────────────────────────────────────────────────────────────
# Root
# ─────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return {
        "service": "Vera Bot — magicpin AI Challenge",
        "version": "1.0.0",
        "endpoints": [
            "GET /v1/healthz",
            "GET /v1/metadata",
            "POST /v1/context",
            "POST /v1/tick",
            "POST /v1/reply",
        ],
    }


# ─────────────────────────────────────────────────────────────
# Dev runner
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("bot:app", host="0.0.0.0", port=8080, reload=True)
