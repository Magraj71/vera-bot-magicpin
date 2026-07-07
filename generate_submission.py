"""
generate_submission.py

Generates submission.jsonl — 30 lines, one per test pair.
Run AFTER:
  1. Expanding the dataset: python dataset/generate_dataset.py --out dataset/expanded
  2. Starting the bot server: uvicorn vera_bot/bot:app --host 0.0.0.0 --port 8080
  3. Running this script: python generate_submission.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx

BOT_URL = os.getenv("BOT_URL", "http://localhost:8080")
DATASET_DIR = Path("dataset/expanded")
OUTPUT = Path("submission.jsonl")


def load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def push_context(client: httpx.Client, scope: str, context_id: str, payload: dict, version: int = 1):
    resp = client.post(f"{BOT_URL}/v1/context", json={
        "scope": scope,
        "context_id": context_id,
        "version": version,
        "payload": payload,
        "delivered_at": "2026-04-26T09:00:00Z",
    }, timeout=10)
    return resp.json()


def main():
    if not DATASET_DIR.exists():
        print("ERROR: dataset/expanded not found.")
        print("Run: cd dataset && python generate_dataset.py --out expanded")
        sys.exit(1)

    test_pairs_path = DATASET_DIR / "test_pairs.json"
    if not test_pairs_path.exists():
        print("ERROR: dataset/expanded/test_pairs.json not found.")
        sys.exit(1)

    test_pairs = load_json(test_pairs_path)["pairs"]
    print(f"Loaded {len(test_pairs)} test pairs")

    with httpx.Client() as client:
        # Verify bot is running
        try:
            resp = client.get(f"{BOT_URL}/v1/healthz", timeout=5)
            print(f"Bot health: {resp.json()}")
        except Exception as e:
            print(f"ERROR: Bot not reachable at {BOT_URL}: {e}")
            sys.exit(1)

        # Push all base contexts
        print("\nPushing category contexts...")
        for cat_file in (DATASET_DIR / "categories").glob("*.json"):
            cat = load_json(cat_file)
            r = push_context(client, "category", cat["slug"], cat)
            print(f"  {cat['slug']}: {r.get('accepted', '?')}")

        print("Pushing merchant contexts...")
        merchants: dict[str, dict] = {}
        for m_file in sorted((DATASET_DIR / "merchants").glob("*.json")):
            m = load_json(m_file)
            mid = m["merchant_id"]
            merchants[mid] = m
            r = push_context(client, "merchant", mid, m)
            if not r.get("accepted"):
                print(f"  WARNING: {mid}: {r}")

        print("Pushing customer contexts...")
        for c_file in sorted((DATASET_DIR / "customers").glob("*.json")):
            c = load_json(c_file)
            cid = c["customer_id"]
            push_context(client, "customer", cid, c)

        print("Pushing trigger contexts...")
        triggers: dict[str, dict] = {}
        for t_file in sorted((DATASET_DIR / "triggers").glob("*.json")):
            t = load_json(t_file)
            tid = t["id"]
            triggers[tid] = t
            push_context(client, "trigger", tid, t)

        print(f"\nContext push complete. Generating {len(test_pairs)} submissions...\n")

        results = []
        for pair in test_pairs:
            test_id = pair["test_id"]
            trigger_id = pair["trigger_id"]
            merchant_id = pair["merchant_id"]

            print(f"Processing {test_id}: trigger={trigger_id} merchant={merchant_id}")

            # Call tick with just this trigger
            try:
                resp = client.post(f"{BOT_URL}/v1/tick", json={
                    "now": "2026-04-26T10:00:00Z",
                    "available_triggers": [trigger_id],
                }, timeout=30)
                tick_result = resp.json()
                actions = tick_result.get("actions", [])
            except Exception as e:
                print(f"  ERROR calling tick: {e}")
                actions = []

            if actions:
                action = actions[0]
                results.append({
                    "test_id": test_id,
                    "body": action.get("body", ""),
                    "cta": action.get("cta", "open_ended"),
                    "send_as": action.get("send_as", "vera"),
                    "suppression_key": action.get("suppression_key", ""),
                    "rationale": action.get("rationale", ""),
                    "trigger_id": trigger_id,
                    "merchant_id": merchant_id,
                })
                print(f"  ✓ Body: {action.get('body','')[:80]}...")
            else:
                # Fallback: empty actions (trigger was suppressed or no context)
                print(f"  ! No action generated (suppressed or missing context)")
                results.append({
                    "test_id": test_id,
                    "body": "",
                    "cta": "open_ended",
                    "send_as": "vera",
                    "suppression_key": "",
                    "rationale": "No action generated",
                    "trigger_id": trigger_id,
                    "merchant_id": merchant_id,
                })

            time.sleep(4.5)  # 15 RPM limit for free tier

    # Write JSONL
    with open(OUTPUT, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"\nDone. Wrote {len(results)} entries to {OUTPUT}")

    # Summary
    non_empty = sum(1 for r in results if r["body"])
    print(f"Non-empty messages: {non_empty}/{len(results)}")


if __name__ == "__main__":
    main()
