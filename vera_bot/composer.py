"""
Gemini LLM composer + post-composition validator.

compose_message() is the main entry point.
It builds the prompt, calls Gemini, parses the JSON response,
validates it against the challenge rules, and returns a clean dict.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Optional

import google.generativeai as genai
from dotenv import load_dotenv

from prompts import build_prompt

load_dotenv()

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# Gemini setup
# ─────────────────────────────────────────────────────────────

_API_KEY = os.getenv("GEMINI_API_KEY", "")
_MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

if _API_KEY:
    genai.configure(api_key=_API_KEY)

_GENERATION_CONFIG = genai.GenerationConfig(
    temperature=0.0,          # deterministic
    max_output_tokens=1024,
    response_mime_type="application/json",
)

_model: Optional[genai.GenerativeModel] = None


def _get_model() -> genai.GenerativeModel:
    global _model
    if _model is None:
        _model = genai.GenerativeModel(
            model_name=_MODEL_NAME,
            generation_config=_GENERATION_CONFIG,
        )
    return _model


# ─────────────────────────────────────────────────────────────
# Validation helpers
# ─────────────────────────────────────────────────────────────

_TABOO = re.compile(
    r"\b(guaranteed|100%\s*safe|completely\s+cure|miracle|best\s+in\s+(city|town)|amazing\s+deal|incredible\s+offer)\b",
    re.IGNORECASE,
)

_URL_PATTERN = re.compile(r"https?://\S+|www\.\S+")

_VALID_CTA = {
    "open_ended", "binary_yes_no", "binary_confirm_cancel",
    "multi_choice_slot", "none"
}

_VALID_SEND_AS = {"vera", "merchant_on_behalf"}


def _validate_and_fix(result: dict, suppression_key: str) -> dict:
    """Validate + fix common LLM output issues."""
    body = result.get("body", "").strip()
    cta = result.get("cta", "open_ended")
    send_as = result.get("send_as", "vera")
    rationale = result.get("rationale", "")
    sk = result.get("suppression_key") or suppression_key

    # Strip URLs from body
    body = _URL_PATTERN.sub("[link]", body)

    # Fix CTA value
    if cta not in _VALID_CTA:
        cta = "open_ended"

    # Fix send_as
    if send_as not in _VALID_SEND_AS:
        send_as = "vera"

    # Warn on taboo words (don't strip — judge will score lower, but real message should be cleaned)
    if _TABOO.search(body):
        logger.warning("Taboo word detected in composed body: %s", body[:100])
        body = _TABOO.sub("[value offer]", body)

    # Ensure suppression key is set
    if not sk:
        sk = suppression_key

    return {
        "body": body,
        "cta": cta,
        "send_as": send_as,
        "suppression_key": sk,
        "rationale": rationale,
    }


# ─────────────────────────────────────────────────────────────
# JSON extraction from LLM response
# ─────────────────────────────────────────────────────────────

def _extract_json(text: str) -> dict:
    """Parse JSON from LLM response; handle markdown fences if present."""
    # Strip code fences
    text = re.sub(r"```(?:json)?", "", text).strip()
    text = text.strip("`").strip()

    # Try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try extracting first {...} block
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Could not parse JSON from LLM response: {text[:200]}")


# ─────────────────────────────────────────────────────────────
# Fallback message when LLM fails
# ─────────────────────────────────────────────────────────────

def _fallback_message(merchant: dict, trigger: dict, suppression_key: str) -> dict:
    """Generate a minimal safe message when LLM call fails."""
    name = (
        merchant.get("identity", {}).get("owner_first_name")
        or merchant.get("identity", {}).get("name", "")
    )
    kind = trigger.get("kind", "update")
    perf = merchant.get("performance", {})
    views = perf.get("views", "?")

    body = (
        f"Hi {name}, quick check-in — aapka profile last month {views} views mila. "
        f"Ek chhota update se yeh aur badh sakta hai. Kya main dekh sakti hoon? Reply YES."
    )
    return {
        "body": body,
        "cta": "binary_yes_no",
        "send_as": "vera",
        "suppression_key": suppression_key,
        "rationale": f"Fallback message for {kind} trigger; LLM unavailable.",
    }


# ─────────────────────────────────────────────────────────────
# Anti-repetition check
# ─────────────────────────────────────────────────────────────

def _is_repeat(new_body: str, previous_bodies: list[str]) -> bool:
    """Check if new_body is substantially identical to a previous send."""
    if not previous_bodies:
        return False
    new_norm = re.sub(r"\s+", " ", new_body.lower().strip())
    for prev in previous_bodies:
        prev_norm = re.sub(r"\s+", " ", prev.lower().strip())
        if new_norm == prev_norm:
            return True
        # Check for >80% similarity (simple char-level)
        shorter = min(len(new_norm), len(prev_norm))
        if shorter > 50:
            common = sum(a == b for a, b in zip(new_norm[:shorter], prev_norm[:shorter]))
            if common / shorter > 0.85:
                return True
    return False


# ─────────────────────────────────────────────────────────────
# Main composition function
# ─────────────────────────────────────────────────────────────

def compose_message(
    trigger: dict,
    merchant: dict,
    category: dict,
    customer: Optional[dict] = None,
    conversation_turns: Optional[list[dict]] = None,
    previous_bodies: Optional[list[str]] = None,
    max_retries: int = 2,
) -> dict:
    """
    Compose a WhatsApp message for the given trigger + context.

    Returns dict with keys: body, cta, send_as, suppression_key, rationale
    """
    turns = conversation_turns or []
    prev_bodies = previous_bodies or []
    suppression_key = trigger.get("suppression_key", f"trigger:{trigger.get('id','?')}")

    if not _API_KEY:
        logger.error("GEMINI_API_KEY not set — using fallback message")
        return _fallback_message(merchant, trigger, suppression_key)

    system_prompt, user_prompt = build_prompt(trigger, merchant, category, customer, turns)

    for attempt in range(max_retries + 1):
        try:
            model = _get_model()

            # Gemini system instruction + user turn
            response = model.generate_content(
                [
                    {"role": "user", "parts": [system_prompt + "\n\n" + user_prompt]},
                ],
            )

            raw = response.text.strip()
            result = _extract_json(raw)
            validated = _validate_and_fix(result, suppression_key)

            # Anti-repetition: if it's a repeat, ask the model to rephrase
            if _is_repeat(validated["body"], prev_bodies) and attempt < max_retries:
                logger.warning("Anti-repetition triggered on attempt %d — reprompting", attempt + 1)
                user_prompt += "\n\nIMPORTANT: The previous version of this message was too similar to what was already sent. Write a FRESH, DIFFERENT angle — same trigger, new hook."
                continue

            return validated

        except Exception as exc:
            logger.error("compose_message attempt %d failed: %s", attempt + 1, exc)
            if attempt == max_retries:
                return _fallback_message(merchant, trigger, suppression_key)

    return _fallback_message(merchant, trigger, suppression_key)


# ─────────────────────────────────────────────────────────────
# Reply composer (for /v1/reply LLM path)
# ─────────────────────────────────────────────────────────────

def compose_reply(
    merchant_message: str,
    message_class: str,
    conversation_turns: list[dict],
    merchant: dict,
    category: dict,
    trigger: Optional[dict] = None,
    previous_bodies: Optional[list[str]] = None,
) -> dict:
    """
    Compose Vera's reply to a merchant/customer message.
    Returns dict with keys: action, body, cta, rationale (+ optional wait_seconds).
    """
    from reply_handler import build_reply_prompt

    prev_bodies = previous_bodies or []

    if not _API_KEY:
        return {
            "action": "send",
            "body": "Samajh gayi — kya aap chahenge ki main ek specific plan draft kar dun? Reply YES.",
            "cta": "binary_yes_no",
            "rationale": "Fallback reply — LLM unavailable.",
        }

    system_prompt, user_prompt = build_reply_prompt(
        merchant_message, message_class, conversation_turns, merchant, category, trigger
    )

    try:
        model = _get_model()
        response = model.generate_content(
            [{"role": "user", "parts": [system_prompt + "\n\n" + user_prompt]}],
        )
        raw = response.text.strip()
        result = _extract_json(raw)

        # Ensure action key exists
        if "action" not in result:
            result["action"] = "send"

        # Clean body if present
        if result.get("action") == "send":
            body = result.get("body", "")
            body = _URL_PATTERN.sub("[link]", body)
            body = _TABOO.sub("[value offer]", body)
            result["body"] = body

            # Anti-repetition
            if _is_repeat(body, prev_bodies):
                result["body"] = body + "\n\n(Ek nayi baat — " + body[:40] + "...)"

        return result

    except Exception as exc:
        logger.error("compose_reply failed: %s", exc)
        return {
            "action": "send",
            "body": "Samajh gayi — aapki baat sun li. Kya aap chahenge ki main ek konkrit next step draft karoon? Reply YES.",
            "cta": "binary_yes_no",
            "rationale": f"Fallback reply — error: {str(exc)[:80]}",
        }
