"""
Multi-turn conversation reply handler.

Detects:
  - Auto-replies (WhatsApp Business canned responses)
  - Explicit intent transitions ("yes go ahead", "let's do it")
  - Hard-no / opt-out ("stop", "not interested")
  - Hostility / frustration
  - Out-of-scope curveball questions
  - Normal engaged replies (hand off to LLM)

State machine:
  qualifying → actioning → ended
  any        → waiting   (auto-reply detected)
  any        → ended     (hard-no / hostile)
"""
from __future__ import annotations

import re
from typing import Optional


# ─────────────────────────────────────────────────────────────
# Auto-reply signatures
# ─────────────────────────────────────────────────────────────

_AUTO_REPLY_EXACT_PATTERNS = [
    r"thank you for contacting",
    r"thanks for contacting",
    r"aapki jaankari ke liye bahut.?bahut shukriya",
    r"aapki madad ke liye shukriya",
    r"i am an automated",
    r"this is an automated",
    r"main ek automated assistant",
    r"our team will (get back|respond|contact) (to )?you",
    r"hamari team aapse jald hi",
    r"we will respond (shortly|soon|as soon as possible)",
    r"your (message|query) has been received",
    r"we'll be in touch",
    r"out of office",
    r"i'm currently unavailable",
    r"this number is not monitored",
]

_COMPILED_AUTO = [re.compile(p, re.IGNORECASE) for p in _AUTO_REPLY_EXACT_PATTERNS]


def is_auto_reply(message: str) -> bool:
    """Return True if the message looks like a WhatsApp Business auto-reply."""
    msg = message.strip()
    for pattern in _COMPILED_AUTO:
        if pattern.search(msg):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# Intent transition (merchant is ready to commit)
# ─────────────────────────────────────────────────────────────

_INTENT_YES_PATTERNS = [
    r"\b(yes|yeah|yep|yup|haan|ha|ok|okay|sure|absolutely|definitely)\b",
    r"\bgo\s*ahead\b",
    r"\blet'?s?\s*(do\s*it|go|proceed|start)\b",
    r"\bconfirm\b",
    r"\bsend\s+it\b",
    r"\bdo\s*it\b",
    r"\bkaro\b",
    r"\bbhejo\b",
    r"\bshuru\s*karo\b",
    r"\bi'?m\s*(in|interested|ready)\b",
    r"\bsign\s+me\s+up\b",
    r"\bwhat'?s?\s+next\b",
    r"\bproceed\b",
]

_COMPILED_INTENT_YES = [re.compile(p, re.IGNORECASE) for p in _INTENT_YES_PATTERNS]


def is_intent_yes(message: str) -> bool:
    """Return True if merchant is explicitly confirming / ready to act."""
    msg = message.strip()
    # Short messages are almost always direct confirmations
    if len(msg.split()) <= 5:
        for pattern in _COMPILED_INTENT_YES:
            if pattern.search(msg):
                return True
    else:
        # Longer message — require a stronger signal
        strong = [r"\blet'?s?\s+do\s+it\b", r"\bgo\s+ahead\b", r"\bconfirm\b", r"\bproceed\b"]
        for p in strong:
            if re.search(p, msg, re.IGNORECASE):
                return True
    return False


# ─────────────────────────────────────────────────────────────
# Hard-no / opt-out
# ─────────────────────────────────────────────────────────────

_HARD_NO_PATTERNS = [
    r"\bnot\s+interested\b",
    r"\bno\s+thanks?\b",
    r"\bstop\s+(messaging|sending|texting|calling)\b",
    r"\bdo\s+not\s+(contact|message|send)\b",
    r"\bunsubscribe\b",
    r"\bopt\s*[\-]?out\b",
    r"\bblock\b",
    r"\bleave\s+me\s+alone\b",
    r"\bmujhe\s+mat\s+bhejo\b",
    r"\bband\s+karo\b",
    r"\bmat\s+karo\b",
    r"\bnahi\s+chahiye\b",
    r"\bnahi\s+chahte\b",
    r"\bdon'?t\s+(bother|contact)\b",
]

_COMPILED_HARD_NO = [re.compile(p, re.IGNORECASE) for p in _HARD_NO_PATTERNS]


def is_hard_no(message: str) -> bool:
    msg = message.strip()
    for pattern in _COMPILED_HARD_NO:
        if pattern.search(msg):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# Hostility / frustration
# ─────────────────────────────────────────────────────────────

_HOSTILE_PATTERNS = [
    r"\bwhy are you (bothering|disturbing|messaging)\b",
    r"\buseless\b",
    r"\bwaste\s*of\s*(time|money)\b",
    r"\bstop\s+(this|it|now)\b",
    r"\bkya\s+bakwas\b",
    r"\bbakwaas\b",
    r"\bfaaltu\b",
    r"\bnuisance\b",
    r"\bannoying\b",
    r"\bscam\b",
    r"\bspam\b",
]

_COMPILED_HOSTILE = [re.compile(p, re.IGNORECASE) for p in _HOSTILE_PATTERNS]


def is_hostile(message: str) -> bool:
    msg = message.strip()
    for pattern in _COMPILED_HOSTILE:
        if pattern.search(msg):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# Out-of-scope detection
# ─────────────────────────────────────────────────────────────

_OOS_PATTERNS = [
    r"\bgst\s*(filing|return|form)\b",
    r"\btax\s*(filing|return|advice)\b",
    r"\bloan\b",
    r"\bcredit\s*card\b",
    r"\binsurance\b",
    r"\bjob\s*posting\b",
    r"\brecruit(ing|ment)\b",
    r"\baccounting\b",
    r"\blegal\s*(advice|help)\b",
    r"\bvisa\b",
    r"\bpassport\b",
]

_COMPILED_OOS = [re.compile(p, re.IGNORECASE) for p in _OOS_PATTERNS]


def is_out_of_scope(message: str) -> bool:
    msg = message.strip()
    for pattern in _COMPILED_OOS:
        if pattern.search(msg):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# Classify incoming message
# ─────────────────────────────────────────────────────────────

MessageClass = str  # "auto_reply" | "hard_no" | "hostile" | "oos" | "intent_yes" | "engaged"


def classify_message(message: str, prev_messages_same: int = 0) -> MessageClass:
    """
    Classify the incoming merchant message into a handling category.
    prev_messages_same: how many consecutive identical messages have been seen.
    """
    if prev_messages_same >= 1 or is_auto_reply(message):
        return "auto_reply"
    if is_hostile(message):
        return "hostile"
    if is_hard_no(message):
        return "hard_no"
    if is_out_of_scope(message):
        return "oos"
    if is_intent_yes(message):
        return "intent_yes"
    return "engaged"


# ─────────────────────────────────────────────────────────────
# Static reply actions for non-LLM cases
# ─────────────────────────────────────────────────────────────

def auto_reply_response(consecutive_count: int, conv_state: str) -> dict:
    """
    Auto-reply detected. Strategy:
    - 1st time: send one gentle flag-for-owner message
    - 2nd time same: wait 4 hours
    - 3rd+ time: end conversation
    """
    if consecutive_count == 1 and conv_state != "auto_replied_once":
        return {
            "action": "send",
            "body": "Looks like an auto-reply 😊 Jab owner yeh dekhein, please reply 'YES' to continue.",
            "cta": "binary_yes_no",
            "rationale": "Detected auto-reply (canned 'Thank you' phrasing); flagging for owner with one lightweight prompt."
        }
    elif consecutive_count == 2:
        return {
            "action": "wait",
            "wait_seconds": 14400,
            "rationale": "Same auto-reply twice in a row → owner not at phone. Backing off 4 hours."
        }
    else:
        return {
            "action": "end",
            "rationale": "Auto-reply 3+ times in a row with no real engagement. Closing conversation to avoid spam."
        }


def hard_no_response() -> dict:
    return {
        "action": "send",
        "body": "Bilkul samajh gaye. Main aur message nahi karungi. Agar kabhi kuch chahiye, 'Hi Vera' type karein. 🙏",
        "cta": "none",
        "rationale": "Merchant explicitly opted out. Sending one polite closing message before ending."
    }


def hostile_response() -> dict:
    return {
        "action": "end",
        "rationale": "Merchant expressed frustration/hostility. Ending immediately without further engagement."
    }


def oos_response(merchant_message: str, original_topic: str = "") -> dict:
    """Politely decline and redirect back to the original topic."""
    redirect = f" Back to {original_topic} —" if original_topic else ""
    return {
        "action": "send",
        "body": f"Yeh {_extract_oos_topic(merchant_message)} meri scope se bahar hai — uske liye apne CA ya specialist se baat karein.{redirect} kya main aapke profile ya business performance mein kuch aur help kar sakti hoon?",
        "cta": "open_ended",
        "rationale": "Out-of-scope request politely declined; redirected back to Vera's domain."
    }


def _extract_oos_topic(msg: str) -> str:
    if re.search(r"gst", msg, re.I):
        return "GST filing"
    if re.search(r"tax", msg, re.I):
        return "tax filing"
    if re.search(r"loan", msg, re.I):
        return "loan"
    if re.search(r"insurance", msg, re.I):
        return "insurance"
    return "yeh kaam"


# ─────────────────────────────────────────────────────────────
# Build LLM reply prompt for engaged / intent-yes messages
# ─────────────────────────────────────────────────────────────

REPLY_SYSTEM_PROMPT = """You are Vera, magicpin's merchant AI assistant on WhatsApp.

CORE RULES:
1. WhatsApp reply — short, direct, no preamble.
2. If the merchant said YES / confirmed / let's do it → IMMEDIATELY give the next action step. Do NOT ask more qualifying questions.
3. If they asked a question, answer it concisely.
4. End with ONE clear CTA or close naturally.
5. NEVER use: "guaranteed", "100% safe", "completely cure", "miracle", "AMAZING DEAL!"
6. NEVER repeat what you already said verbatim.
7. Hindi-English code-mix if merchant language preference includes Hindi.
8. Keep under 200 words.

OUTPUT FORMAT — respond ONLY with valid JSON, no markdown fences:
{
  "action": "send",
  "body": "<reply text>",
  "cta": "<open_ended | binary_yes_no | binary_confirm_cancel | multi_choice_slot | none>",
  "rationale": "<1-2 sentences>"
}
"""


def build_reply_prompt(
    merchant_message: str,
    message_class: MessageClass,
    conversation_turns: list[dict],
    merchant: dict,
    category: dict,
    trigger: Optional[dict] = None,
) -> tuple[str, str]:
    """Build the LLM prompt for an engaged or intent_yes reply."""
    from prompts import _fmt_merchant, _fmt_category, _conv_history_block

    conv_hist = _conv_history_block(conversation_turns)
    merch_block = _fmt_merchant(merchant)
    cat_block = _fmt_category(category)
    trg_info = f"Original trigger kind: {trigger.get('kind','?')}" if trigger else ""

    intent_note = ""
    if message_class == "intent_yes":
        intent_note = """
!!! INTENT TRANSITION DETECTED !!!
The merchant has explicitly said YES / agreed to proceed.
DO NOT ask more qualifying questions.
Immediately provide the next concrete action step.
"""

    user_prompt = f"""
=== MERCHANT ===
{merch_block}

=== CATEGORY ===
{cat_block}

{trg_info}

=== CONVERSATION HISTORY ===
{conv_hist}

=== MERCHANT JUST SAID ===
"{merchant_message}"
{intent_note}

Write Vera's next WhatsApp reply. Follow the output format exactly.
"""
    return REPLY_SYSTEM_PROMPT, user_prompt
