"""
In-memory context store with versioning and suppression key registry.
Thread-safe via a simple dict (single-process; no concurrent writes expected).
"""
from __future__ import annotations

import threading
from typing import Any, Optional


class ContextStore:
    """
    Stores (scope, context_id) → {version, payload}.
    Idempotent: re-posting the same version is a no-op (returns False).
    Higher version replaces lower version atomically.
    """

    def __init__(self):
        self._lock = threading.Lock()
        # (scope, context_id) → {"version": int, "payload": dict}
        self._store: dict[tuple[str, str], dict[str, Any]] = {}
        # suppression_key → True (fired; don't re-fire this tick window)
        self._suppressed: set[str] = set()
        # conversation_id → list of {"from", "body"} dicts (last 20 turns)
        self._conversations: dict[str, list[dict]] = {}
        # conversation_id → "qualifying" | "actioning" | "waiting" | "ended"
        self._conv_state: dict[str, str] = {}
        # conversation_id → {"merchant_id", "customer_id", "trigger_id"}
        self._conv_meta: dict[str, dict] = {}

    # ──────────────────────────────────────────
    # Context CRUD
    # ──────────────────────────────────────────

    def push(self, scope: str, context_id: str, version: int, payload: dict) -> str:
        """
        Returns:
            "accepted"         — new version stored
            "stale_version"    — we already have a higher or equal version
            "invalid_scope"    — scope not recognised
        """
        valid_scopes = {"category", "merchant", "customer", "trigger"}
        if scope not in valid_scopes:
            return "invalid_scope"

        key = (scope, context_id)
        with self._lock:
            existing = self._store.get(key)
            if existing is not None and existing["version"] >= version:
                return "stale_version"
            self._store[key] = {"version": version, "payload": payload}
        return "accepted"

    def get(self, scope: str, context_id: str) -> Optional[dict]:
        """Return the payload dict or None if not found."""
        rec = self._store.get((scope, context_id))
        return rec["payload"] if rec else None

    def get_version(self, scope: str, context_id: str) -> Optional[int]:
        rec = self._store.get((scope, context_id))
        return rec["version"] if rec else None

    def counts(self) -> dict[str, int]:
        counts = {"category": 0, "merchant": 0, "customer": 0, "trigger": 0}
        for (scope, _) in self._store:
            if scope in counts:
                counts[scope] += 1
        return counts

    def all_of_scope(self, scope: str) -> list[dict]:
        """Return all payloads for a given scope."""
        return [
            rec["payload"]
            for (s, _), rec in self._store.items()
            if s == scope
        ]

    # ──────────────────────────────────────────
    # Suppression
    # ──────────────────────────────────────────

    def is_suppressed(self, key: str) -> bool:
        return key in self._suppressed

    def suppress(self, key: str):
        self._suppressed.add(key)

    def clear_suppression(self, key: str):
        self._suppressed.discard(key)

    # ──────────────────────────────────────────
    # Conversation state
    # ──────────────────────────────────────────

    def add_turn(self, conv_id: str, from_role: str, body: str):
        if conv_id not in self._conversations:
            self._conversations[conv_id] = []
        self._conversations[conv_id].append({"from": from_role, "body": body})
        # Keep only last 20 turns to avoid prompt bloat
        if len(self._conversations[conv_id]) > 20:
            self._conversations[conv_id] = self._conversations[conv_id][-20:]

    def get_turns(self, conv_id: str) -> list[dict]:
        return self._conversations.get(conv_id, [])

    def get_last_bot_body(self, conv_id: str) -> Optional[str]:
        """Return the last message body sent by the bot in this conversation."""
        for turn in reversed(self._conversations.get(conv_id, [])):
            if turn["from"] == "vera":
                return turn["body"]
        return None

    def get_conv_state(self, conv_id: str) -> str:
        return self._conv_state.get(conv_id, "qualifying")

    def set_conv_state(self, conv_id: str, state: str):
        self._conv_state[conv_id] = state

    def get_conv_meta(self, conv_id: str) -> dict:
        return self._conv_meta.get(conv_id, {})

    def set_conv_meta(self, conv_id: str, meta: dict):
        self._conv_meta[conv_id] = meta

    def is_conversation_ended(self, conv_id: str) -> bool:
        return self._conv_state.get(conv_id) == "ended"

    def count_consecutive_identical_merchant_replies(self, conv_id: str) -> int:
        """Count how many times the same text was sent consecutively by the merchant."""
        turns = self._conversations.get(conv_id, [])
        merchant_turns = [t["body"] for t in turns if t["from"] in ("merchant", "customer")]
        if not merchant_turns:
            return 0
        last = merchant_turns[-1]
        count = 0
        for t in reversed(merchant_turns):
            if t == last:
                count += 1
            else:
                break
        return count

    def wipe(self):
        """Called on teardown — clear all state."""
        with self._lock:
            self._store.clear()
            self._suppressed.clear()
            self._conversations.clear()
            self._conv_state.clear()
            self._conv_meta.clear()
