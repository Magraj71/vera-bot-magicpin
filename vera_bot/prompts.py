"""
Prompt templates for each trigger kind.

Each builder returns a (system_prompt, user_prompt) tuple ready for the Gemini API.
The prompts embed all relevant context directly — no retrieval needed.
"""
from __future__ import annotations

import json
from typing import Optional


# ─────────────────────────────────────────────────────────────
# Shared system preamble (injected into every call)
# ─────────────────────────────────────────────────────────────

SYSTEM_PREAMBLE = """You are Vera, magicpin's merchant AI assistant that messages merchants on WhatsApp.

CORE RULES:
1. WhatsApp message — short, direct, no long preambles. No "I hope you're doing well."
2. Always anchor on ONE concrete, verifiable fact (number, date, source citation, stat).
3. Voice matches the category: dentists = peer/clinical; salons = warm/aspirational; restaurants = energetic; gyms = motivational; pharmacies = professional.
4. Hindi-English code-mix encouraged where merchant language preference is "hi", "hi-en mix" or languages include "hi".
5. End with a SINGLE clear CTA — binary YES/STOP, open question, or slot choice. Never multiple CTAs.
6. NEVER use: "guaranteed", "100% safe", "completely cure", "miracle", "best in city", "AMAZING DEAL!"
7. NEVER repeat what was already said in prior conversation turns verbatim.
8. NEVER fabricate data not in the context (no invented stats, fake competitor names, fake citations).
9. NEVER include raw URLs in the message body.
10. Keep messages under 250 words. Shorter is better.

OUTPUT FORMAT — respond ONLY with valid JSON, no markdown fences, exactly these keys:
{
  "body": "<the WhatsApp message text>",
  "cta": "<open_ended | binary_yes_no | binary_confirm_cancel | multi_choice_slot | none>",
  "send_as": "<vera | merchant_on_behalf>",
  "suppression_key": "<string>",
  "rationale": "<1-2 sentences explaining what lever you used and why>"
}
"""


# ─────────────────────────────────────────────────────────────
# Helper: format context blocks concisely
# ─────────────────────────────────────────────────────────────

def _fmt_merchant(m: dict) -> str:
    identity = m.get("identity", {})
    perf = m.get("performance", {})
    sub = m.get("subscription", {})
    signals = m.get("signals", [])
    offers = [o["title"] for o in m.get("offers", []) if o.get("status") == "active"]
    hist = m.get("conversation_history", [])
    ca = m.get("customer_aggregate", {})

    name = identity.get("owner_first_name") or identity.get("name", "")
    biz = identity.get("name", "")
    city = identity.get("city", "")
    loc = identity.get("locality", "")
    langs = identity.get("languages", ["en"])
    verified = identity.get("verified", False)

    lines = [
        f"Merchant: {biz} ({name}), {loc}, {city}",
        f"Languages: {langs} | Verified GBP: {verified}",
        f"Subscription: {sub.get('status')} {sub.get('plan','')} — {sub.get('days_remaining','?')} days left",
        f"30d Performance: views={perf.get('views','?')}, calls={perf.get('calls','?')}, "
        f"ctr={perf.get('ctr','?')}, directions={perf.get('directions','?')}",
        f"7d delta: views {perf.get('delta_7d',{}).get('views_pct','?'):+.0%} calls {perf.get('delta_7d',{}).get('calls_pct','?'):+.0%}"
        if isinstance(perf.get("delta_7d"), dict) else "",
        f"Active offers: {offers or 'none'}",
        f"Signals: {signals}",
        f"Customer aggregate: {ca}",
    ]
    if hist:
        last = hist[-1]
        lines.append(f"Last Vera touch: {last.get('ts','?')} — {last.get('engagement','?')}")
    return "\n".join(l for l in lines if l)


def _fmt_category(cat: dict) -> str:
    voice = cat.get("voice", {})
    peer = cat.get("peer_stats", {})
    seasonal = cat.get("seasonal_beats", [])
    trend = cat.get("trend_signals", [])
    digest_items = cat.get("digest", [])

    lines = [
        f"Category: {cat.get('slug','?')} | Tone: {voice.get('tone','?')} | Register: {voice.get('register','?')}",
        f"Taboo words: {voice.get('vocab_taboo', [])}",
        f"Peer stats: avg_ctr={peer.get('avg_ctr','?')}, avg_reviews={peer.get('avg_review_count','?')}, "
        f"avg_views_30d={peer.get('avg_views_30d','?')}, avg_calls_30d={peer.get('avg_calls_30d','?')}",
        f"Offers catalog: {[o['title'] for o in cat.get('offer_catalog',[])[:5]]}",
        f"Seasonal: {[s['note'] for s in seasonal[:3]]}",
        f"Trends: {[t.get('query','') + ' ' + str(int(t.get('delta_yoy',0)*100)) + '%YoY' for t in trend[:3]]}",
        "Digest items:",
    ]
    for d in digest_items[:5]:
        lines.append(f"  [{d.get('kind','?')}] {d.get('title','?')} — {d.get('source','?')}"
                     + (f" (n={d.get('trial_n')})" if d.get('trial_n') else "")
                     + (f" | summary: {d.get('summary','')[:120]}" if d.get('summary') else ""))
    return "\n".join(lines)


def _fmt_customer(cust: dict) -> str:
    identity = cust.get("identity", {})
    rel = cust.get("relationship", {})
    prefs = cust.get("preferences", {})
    lines = [
        f"Customer: {identity.get('name','?')}, lang={identity.get('language_pref','?')}, age={identity.get('age_band','?')}",
        f"State: {cust.get('state','?')} | visits_total={rel.get('visits_total','?')} | last_visit={rel.get('last_visit','?')}",
        f"Services received: {rel.get('services_received',[])}",
        f"Preferences: channel={prefs.get('channel','?')}, slots={prefs.get('preferred_slots','?')}",
        f"Consent scope: {cust.get('consent',{}).get('scope',[])}",
    ]
    return "\n".join(lines)


def _fmt_trigger(trg: dict, category: dict) -> str:
    payload = trg.get("payload", {})
    # Resolve digest item if referenced
    top_item = None
    if "top_item_id" in payload:
        for d in category.get("digest", []):
            if d.get("id") == payload["top_item_id"]:
                top_item = d
                break

    lines = [
        f"Trigger: kind={trg.get('kind','?')}, source={trg.get('source','?')}, scope={trg.get('scope','?')}",
        f"Urgency: {trg.get('urgency','?')}/5 | Expires: {trg.get('expires_at','?')}",
        f"Payload: {json.dumps(payload, ensure_ascii=False)[:300]}",
    ]
    if top_item:
        lines.append(
            f"Digest item: [{top_item.get('kind')}] \"{top_item.get('title')}\" "
            f"— {top_item.get('source','')} n={top_item.get('trial_n','')} "
            f"| {top_item.get('summary','')[:200]}"
        )
    return "\n".join(lines)


def _conv_history_block(turns: list[dict]) -> str:
    if not turns:
        return "No prior conversation turns."
    lines = []
    for t in turns[-6:]:  # last 6 turns only
        role = "Vera" if t["from"] == "vera" else "Merchant"
        lines.append(f"[{role}]: {t['body'][:200]}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────
# Trigger-kind → specialised user prompt
# ─────────────────────────────────────────────────────────────

def build_prompt(
    trigger: dict,
    merchant: dict,
    category: dict,
    customer: Optional[dict],
    conversation_turns: list[dict],
) -> tuple[str, str]:
    """Returns (system_prompt, user_prompt) for the LLM."""
    kind = trigger.get("kind", "generic")
    builder = _TRIGGER_BUILDERS.get(kind, _generic)
    return SYSTEM_PREAMBLE, builder(trigger, merchant, category, customer, conversation_turns)


# ─── Individual trigger builders ─────────────────────────────

def _ctx_block(trigger, merchant, category, customer, turns) -> str:
    """Shared context block prepended to every prompt."""
    block = f"""
=== CATEGORY CONTEXT ===
{_fmt_category(category)}

=== MERCHANT CONTEXT ===
{_fmt_merchant(merchant)}

=== TRIGGER ===
{_fmt_trigger(trigger, category)}
"""
    if customer:
        block += f"""
=== CUSTOMER CONTEXT ===
{_fmt_customer(customer)}
"""
    if turns:
        block += f"""
=== CONVERSATION HISTORY (most recent last) ===
{_conv_history_block(turns)}
"""
    return block


def _research_digest(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    top_item_id = payload.get("top_item_id")
    digest = category.get("digest", [])
    item = next((d for d in digest if d.get("id") == top_item_id), digest[0] if digest else {})
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a proactive WhatsApp message to {merchant_name} about the research digest item above.

REQUIREMENTS:
- Open with the merchant's name (Dr. FirstName for dentists, else first name)
- Name the journal/source and the key stat (e.g., "2,100-patient trial, 38% better")
- Connect it to THIS merchant's patient cohort or signals (use the signals list)
- Offer to pull the abstract or draft a patient-education WhatsApp they can reshare
- CTA: open_ended (offer to do something)
- Tone: peer-to-peer, not promotional
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _regulation_change(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    deadline = payload.get("deadline_iso", "upcoming deadline")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a compliance-alert WhatsApp to {merchant_name} about the regulation change in the trigger.

REQUIREMENTS:
- Lead with the specific regulation name + effective date (from payload or digest item)
- State the practical implication in one sentence (what changes, by when)
- Offer effort externalization: "I can draft the checklist / SOP update — reply YES to start"
- Use loss aversion: what happens if not compliant
- CTA: binary_yes_no
- Tone: collegial but serious — not alarmist
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _perf_dip(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    metric = payload.get("metric", "calls")
    delta = payload.get("delta_pct", 0)
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    peer = category.get("peer_stats", {})

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a performance-dip alert WhatsApp to {merchant_name}.

REQUIREMENTS:
- Cite the exact metric and delta (e.g., "calls dropped {abs(int(delta*100))}% this week")
- Compare to peer benchmark if available ({peer.get('avg_calls_30d','?')} avg calls/30d for peers)
- Frame as loss aversion: "you're leaving X on the table"
- Suggest ONE specific action (post photos, re-activate an offer, update business hours)
- CTA: binary_yes_no ("Reply YES and I'll draft the fix")
- Keep it under 100 words — no fluff
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _perf_spike(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    metric = payload.get("metric", "views")
    delta = payload.get("delta_pct", 0)
    driver = payload.get("likely_driver", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a performance-spike celebration WhatsApp to {merchant_name}.

REQUIREMENTS:
- Acknowledge the win with the exact stat (e.g., "{metric} up {int(delta*100)}% this week")
- If likely_driver is provided ("{driver}"), mention it
- Suggest the next lever to sustain momentum (add a post, run a flash offer, etc.)
- Use curiosity: "want me to double down on what's working?"
- CTA: open_ended
- Tone: warm, collegial — not gushing
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _recall_due(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    slots = payload.get("available_slots", [])
    service_due = payload.get("service_due", "recall visit")
    cust = customer or {}
    cust_name = cust.get("identity", {}).get("name", "Patient")
    lang_pref = cust.get("identity", {}).get("language_pref", "en")
    offers = [o["title"] for o in merchant.get("offers", []) if o.get("status") == "active"]
    merchant_biz = merchant.get("identity", {}).get("name", "clinic")

    slot_text = ""
    if slots:
        slot_text = " | ".join(s.get("label", "") for s in slots[:2])

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a recall-reminder WhatsApp to {cust_name} ON BEHALF of {merchant_biz}.

REQUIREMENTS:
- send_as: merchant_on_behalf
- Greet with customer name + merchant name ("Hi {cust_name}, {merchant_biz} here")
- State what service is due and how long since last visit
- Offer specific available slots: {slot_text or "suggest they reply with preferred time"}
- If there's an active offer: mention it ({offers[0] if offers else "complimentary item if applicable"})
- Language: {lang_pref} — if "hi-en mix" or "hi", mix Hindi naturally
- CTA: multi_choice_slot (Reply 1 for slot A, 2 for slot B) or binary_yes_no if no slots
- NO medical claims; NO "guaranteed"
- suppression_key: use the trigger's suppression_key
"""


def _festival_upcoming(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    festival = payload.get("festival", "upcoming festival")
    days_until = payload.get("days_until", "soon")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    offers = [o["title"] for o in merchant.get("offers", []) if o.get("status") == "active"]

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a festival-opportunity WhatsApp to {merchant_name} about {festival} ({days_until} days away).

REQUIREMENTS:
- Use time-bounded loss aversion: booking window closes, others are already planning
- Reference social proof: "3 similar {category.get('slug','merchants')} in your area already ran X"
- Suggest a specific, category-appropriate offer (from offer_catalog or active offers)
- Offer effort externalization: "I can draft the WhatsApp campaign — just say GO"
- CTA: binary_yes_no
- Keep it punchy — one hook sentence, one stat, one CTA
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _competitor_opened(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    comp_name = payload.get("competitor_name", "a competitor")
    dist_km = payload.get("distance_km", "nearby")
    their_offer = payload.get("their_offer", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    perf = merchant.get("performance", {})
    peer = category.get("peer_stats", {})

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a competitor-alert WhatsApp to {merchant_name}.

REQUIREMENTS:
- Name the competitor ({comp_name}), distance ({dist_km} km away), their offer if known ("{their_offer}")
- Use loss aversion: "they'll start capturing searches you're currently winning"
- Suggest 1-2 concrete defensive moves (update GBP description, activate an offer, request reviews)
- Compare their CTR/rating vs merchant's if merchant is stronger — use as anchor
- CTA: binary_yes_no ("Want me to draft a counter-offer?")
- Tone: informative, not alarmist
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _dormant_with_vera(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    days = payload.get("days_since_last_merchant_message", "14")
    last_topic = payload.get("last_topic", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    signals = merchant.get("signals", [])

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a re-engagement WhatsApp to {merchant_name} who hasn't replied in {days} days (last topic: {last_topic}).

REQUIREMENTS:
- DON'T remind them they haven't replied — that's guilt-tripping
- Open with something curious or useful: a data point, a trend, or a genuine question
- Use "asking the merchant" lever: ask one question about their business this week
- Keep it under 60 words — this is a lightweight touch
- CTA: open_ended (just a question or a "want me to check X?")
- If signals list is non-empty ({signals}), use one signal as the hook
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _renewal_due(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    days_left = payload.get("days_remaining", merchant.get("subscription", {}).get("days_remaining", 14))
    plan = payload.get("plan", merchant.get("subscription", {}).get("plan", "Pro"))
    amount = payload.get("renewal_amount", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    perf = merchant.get("performance", {})

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a subscription renewal WhatsApp to {merchant_name} ({days_left} days left on {plan}).

REQUIREMENTS:
- Lead with their ROI: "Your {plan} brought {perf.get('views','X')} views + {perf.get('calls','Y')} calls this month"
- Frame loss aversion: what they lose when subscription lapses (visibility, calls, customer messages)
- Keep the amount concrete if available (₹{amount})
- CTA: binary_yes_no ("Reply YES and I'll send the renewal link")
- No grovelling — peer tone
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _milestone_reached(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    metric = payload.get("metric", "reviews")
    value = payload.get("value_now", "?")
    milestone = payload.get("milestone_value", "?")
    imminent = payload.get("is_imminent", False)
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a milestone-celebration WhatsApp to {merchant_name}.
Milestone: {metric} = {value} ({"approaching" if imminent else "just hit"} {milestone}).

REQUIREMENTS:
- Celebrate briefly (one sentence, no exclamation overuse)
- If imminent (not yet hit): frame as "X reviews away from {milestone} — want me to nudge a few recent customers?"
- If hit: congratulate + suggest next milestone or action to capitalise on momentum
- Use social proof: where do they rank vs peers?
- CTA: open_ended or binary_yes_no
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _review_theme(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    theme = payload.get("theme", "service issue")
    count = payload.get("occurrences_30d", "multiple")
    quote = payload.get("common_quote", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a review-theme-alert WhatsApp to {merchant_name}.
Theme: "{theme}" appeared {count} times in 30 days. Sample quote: "{quote}"

REQUIREMENTS:
- State the theme plainly and factually — no judgment
- Give the exact count for credibility
- Suggest one specific operational fix or response strategy
- Offer to draft a template reply they can use on the reviews
- CTA: binary_yes_no
- Tone: peer-advisor, not report-card
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _curious_ask(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    ask_template = payload.get("ask_template", "what_service_in_demand_this_week")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    cat_slug = category.get("slug", "business")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a curiosity-ask WhatsApp to {merchant_name} (ask_template: {ask_template}).

REQUIREMENTS:
- Ask ONE genuine, useful question about their business this week
- Frame it as you wanting to help them better (reciprocity lever)
- Keep under 40 words — this is a lightweight pulse check
- Do NOT pitch anything or remind them of any metrics
- CTA: open_ended (just the question)
- Examples of good questions for {cat_slug}: 
  * "What service is getting the most walk-ins this week?"
  * "Koi particular treatment jyada demand mein hai is week?"
  * "Any customer feedback worth acting on this month?"
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _customer_lapsed(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    days_lapsed = payload.get("days_since_last_visit", "?")
    prev_focus = payload.get("previous_focus", "")
    cust = customer or {}
    cust_name = cust.get("identity", {}).get("name", "Customer")
    lang_pref = cust.get("identity", {}).get("language_pref", "en")
    merchant_biz = merchant.get("identity", {}).get("name", "us")
    offers = [o["title"] for o in merchant.get("offers", []) if o.get("status") == "active"]

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a lapsed-customer winback WhatsApp from {merchant_biz} to {cust_name} ({days_lapsed} days since last visit).

REQUIREMENTS:
- send_as: merchant_on_behalf
- Mention it's been {days_lapsed} days and you noticed their absence (empathetic, not guilt-tripping)
- If prev_focus ("{prev_focus}") is known, reference it naturally
- Offer something concrete: a slot, a special rate, an offer ({offers[0] if offers else "exclusive rate for returning customers"})
- Language: {lang_pref}
- CTA: binary_yes_no or multi_choice_slot
- suppression_key: use the trigger's suppression_key
"""


def _trial_followup(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    trial_date = payload.get("trial_date", "recently")
    next_sessions = payload.get("next_session_options", [])
    cust = customer or {}
    cust_name = cust.get("identity", {}).get("name", "there")
    lang_pref = cust.get("identity", {}).get("language_pref", "en")
    merchant_biz = merchant.get("identity", {}).get("name", "us")
    slot_text = " | ".join(s.get("label", "") for s in next_sessions[:2]) if next_sessions else "your preferred time"

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a trial-follow-up WhatsApp from {merchant_biz} to {cust_name} (trial was on {trial_date}).

REQUIREMENTS:
- send_as: merchant_on_behalf
- Warm opening — check how the trial went
- Offer the next session: {slot_text}
- Low-friction CTA: Reply 1 for first slot, 2 for second, or reply with preferred time
- Language: {lang_pref}
- CTA: multi_choice_slot
- suppression_key: use the trigger's suppression_key
"""


def _chronic_refill(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    molecules = payload.get("molecule_list", [])
    runs_out = payload.get("stock_runs_out_iso", "soon")
    delivery_saved = payload.get("delivery_address_saved", False)
    cust = customer or {}
    cust_name = cust.get("identity", {}).get("name", "")
    merchant_biz = merchant.get("identity", {}).get("name", "pharmacy")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a chronic-medication refill reminder from {merchant_biz} to {cust_name}.
Molecules due: {molecules}. Stock runs out: {runs_out}. Delivery address saved: {delivery_saved}.

REQUIREMENTS:
- send_as: merchant_on_behalf
- Mention the specific medications by name (molecules list)
- State when stock runs out (urgency, loss aversion)
- If delivery_address_saved: offer to dispatch immediately ("Reply YES to dispatch now")
- NO medical advice — just logistics reminder
- CTA: binary_yes_no
- suppression_key: use the trigger's suppression_key
"""


def _gbp_unverified(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    uplift = payload.get("estimated_uplift_pct", 0.30)
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    perf = merchant.get("performance", {})

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a GBP-verification nudge WhatsApp to {merchant_name}.

REQUIREMENTS:
- State the specific uplift estimate: verified GBP typically sees ~{int(uplift*100)}% more views
- Use specificity: their current views ({perf.get('views','?')}) → estimated after verification
- Offer effort externalization: "I'll guide you through the 2-minute process — reply YES"
- CTA: binary_yes_no
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _supply_alert(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    molecule = payload.get("molecule", "medication")
    batches = payload.get("affected_batches", [])
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a drug supply / recall alert WhatsApp to {merchant_name}.

REQUIREMENTS:
- Lead with the molecule name and specific batch numbers: {batches}
- State what action to take immediately (quarantine, notify patients, return to distributor)
- Urgency level 5 — this is a safety alert. Tone: professional, urgent, factual
- Offer to draft the patient notification template ("Reply YES for draft")
- CTA: binary_yes_no
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _winback(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    days_since = payload.get("days_since_expiry", "?")
    lapsed_count = payload.get("lapsed_customers_added_since_expiry", "?")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a subscription win-back WhatsApp to {merchant_name} (expired {days_since} days ago).

REQUIREMENTS:
- Open with what they've missed: "{lapsed_count} new customers couldn't reach them on magicpin" (loss aversion)
- Keep the ask light: "15 minutes to reactivate — want me to send the link?"
- NO guilt. NO "you should have renewed". Peer tone.
- CTA: binary_yes_no
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _seasonal_perf_dip(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    season_note = payload.get("season_note", "seasonal slowdown")
    delta = payload.get("delta_pct", 0)
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a seasonal-dip reassurance WhatsApp to {merchant_name}.
Context: {season_note} — views down {abs(int(delta*100))}% (expected seasonally).

REQUIREMENTS:
- Reassure that the dip is expected (this season context)
- Suggest ONE counter-seasonal action (content campaign, off-season offer, cross-sell to different segment)
- Keep positive, forward-looking tone
- CTA: open_ended
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _cde_opportunity(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    credits = payload.get("credits", "")
    fee = payload.get("fee", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a CDE/CPD opportunity WhatsApp to {merchant_name}.
Credits: {credits}. Fee: {fee}.

REQUIREMENTS:
- Name the specific webinar/event from the digest item
- Mention speaker, topic, credits concisely
- State the fee ({fee})
- Connect to what's relevant to THIS merchant's context or signals
- CTA: binary_yes_no ("Interested? Reply YES and I'll send the registration link")
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _active_planning(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    topic = payload.get("intent_topic", "new initiative")
    last_msg = payload.get("merchant_last_message", "")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
The merchant said: "{last_msg}"
They have ACTIVE PLANNING INTENT for: {topic}

Write the NEXT reply to advance their planning intent.

REQUIREMENTS:
- The merchant has expressed intent to take action — DO NOT ask more qualifying questions
- Immediately provide the next concrete step or draft something useful
- Be specific: give a sample structure, pricing, or message they can use
- End with ONE binary CTA: "Reply CONFIRM to proceed" or "Reply YES to draft this"
- CTA: binary_confirm_cancel
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _ipl_event(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    match = payload.get("match", "IPL match")
    city = payload.get("city", "")
    match_time = payload.get("match_time_iso", "tonight")
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write an IPL-event opportunity WhatsApp to {merchant_name} (restaurant/food business in {city}).
Match: {match} tonight.

REQUIREMENTS:
- Frame as "match-night rush opportunity" — people order during IPL
- Suggest a match-night deal or bulk order offer
- Time-bound: "tonight only"
- CTA: binary_yes_no ("Want me to post a quick GBP update + WhatsApp blast?")
- Tone: energetic, collegial
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _category_seasonal(trigger, merchant, category, customer, turns) -> str:
    payload = trigger.get("payload", {})
    trends = payload.get("trends", [])
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a seasonal-demand-shift WhatsApp to {merchant_name} (pharmacy).
Demand shifts this season: {trends}

REQUIREMENTS:
- Highlight the 2 most significant demand shifts with the exact percentages
- Suggest specific shelf/stock action they should take NOW
- Frame as opportunity (not warning)
- CTA: open_ended
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


def _generic(trigger, merchant, category, customer, turns) -> str:
    merchant_name = merchant.get("identity", {}).get("owner_first_name") or merchant.get("identity", {}).get("name", "")
    kind = trigger.get("kind", "update")

    return f"""{_ctx_block(trigger, merchant, category, customer, turns)}
=== YOUR TASK ===
Write a WhatsApp message to {merchant_name} based on the trigger above (kind: {kind}).

REQUIREMENTS:
- Anchor on ONE specific, verifiable fact from the contexts above
- Offer a concrete next step
- End with a single CTA
- Match category voice and merchant language preference
- send_as: vera
- suppression_key: use the trigger's suppression_key
"""


# ─────────────────────────────────────────────────────────────
# Dispatch table
# ─────────────────────────────────────────────────────────────

_TRIGGER_BUILDERS: dict = {
    "research_digest": _research_digest,
    "regulation_change": _regulation_change,
    "perf_dip": _perf_dip,
    "seasonal_perf_dip": _seasonal_perf_dip,
    "perf_spike": _perf_spike,
    "recall_due": _recall_due,
    "festival_upcoming": _festival_upcoming,
    "competitor_opened": _competitor_opened,
    "dormant_with_vera": _dormant_with_vera,
    "renewal_due": _renewal_due,
    "milestone_reached": _milestone_reached,
    "review_theme_emerged": _review_theme,
    "curious_ask_due": _curious_ask,
    "customer_lapsed_soft": _customer_lapsed,
    "customer_lapsed_hard": _customer_lapsed,
    "trial_followup": _trial_followup,
    "chronic_refill_due": _chronic_refill,
    "gbp_unverified": _gbp_unverified,
    "supply_alert": _supply_alert,
    "winback_eligible": _winback,
    "cde_opportunity": _cde_opportunity,
    "active_planning_intent": _active_planning,
    "ipl_match_today": _ipl_event,
    "category_seasonal": _category_seasonal,
    "wedding_package_followup": _customer_lapsed,  # reuse lapsed template
    "appointment_tomorrow": _trial_followup,        # reuse trial template
}
