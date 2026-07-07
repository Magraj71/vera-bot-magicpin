# Vera Bot — magicpin AI Challenge Submission

## Overview

A production-grade "Vera" merchant AI assistant that talks to merchants over WhatsApp, composed from the 4-context framework (category + merchant + trigger + customer).

## Architecture

```
vera_bot/
├── bot.py            — FastAPI server (5 endpoints)
├── composer.py       — Gemini LLM composer + validator
├── reply_handler.py  — Multi-turn conversation logic
├── prompts.py        — 20+ trigger-kind prompt templates
├── context_store.py  — In-memory versioned context storage
├── models.py         — Pydantic request/response models
└── requirements.txt
```

## Approach

### 1. Trigger-kind routing
Each of the 20+ trigger kinds has its own specialised prompt template instead of one monolithic prompt. This drives category fit and trigger relevance scores up significantly.

### 2. Compulsion levers per trigger
- **research_digest** → Specificity (trial_n, source citation) + Curiosity
- **perf_dip** → Loss aversion + Social proof (peer benchmark)
- **competitor_opened** → Loss aversion + Specificity (distance, their price)
- **recall_due** → Specificity (real slots) + Effort externalization
- **dormant_with_vera** → Asking the merchant + Curiosity

### 3. Auto-reply detection (3-stage)
1. Pattern match against 15+ known canned phrases
2. Consecutive identical message detection
3. Semantic markers ("automated assistant", "team will respond")

Strategy: flag once for owner → wait 4h → exit after 3x.

### 4. Intent state machine
```
qualifying → actioning  (when merchant says "yes/go ahead/let's do it")
actioning  → ended      (after action confirmed or 3 unanswered turns)
any        → ended      (hard-no / hostile)
any        → waiting    (auto-reply → back off)
```

### 5. Post-LLM validation
- URL stripping (no raw links in body per spec)
- Taboo word detection + replacement
- Anti-repetition: 85% similarity check → reprompt with different angle
- CTA normalisation to valid enum values

### 6. Context adaptation
Atomic version replacement on each `/v1/context` call. The very next `/v1/tick` uses the freshest data — ensuring Phase 3 adaptive injection bonus.

## What would have helped
- Historical open/read rates per merchant to prioritise which trigger to fire
- Actual WhatsApp Business approved template IDs (currently using sensible naming conventions)
- Per-category voice examples from real Vera production data

## Setup

```bash
cd vera_bot
pip install -r requirements.txt
cp .env.example .env
# Edit .env and add your GEMINI_API_KEY
uvicorn bot:app --host 0.0.0.0 --port 8080
```

## Test

```bash
# Healthz
curl http://localhost:8080/v1/healthz

# Push dentist category
curl -X POST http://localhost:8080/v1/context \
  -H "Content-Type: application/json" \
  -d @../dataset/categories/dentists.json

# Run judge simulator
cd .. && python judge_simulator.py
```

## Tradeoffs

| Decision | Rationale |
|---|---|
| Gemini 2.0 Flash (temp=0) | Fast (<5s), deterministic, strong Hindi-English |
| In-memory store | Simpler, fast enough for 60-min test window |
| 20+ specialised prompts | Better scores than one generic prompt |
| No retrieval/vector DB | All context fits in prompt; retrieval adds latency |
