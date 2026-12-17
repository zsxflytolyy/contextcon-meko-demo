#!/usr/bin/env python3
"""Narrated two-agent demo replay for screen recording.

Scene (the conflict shot):
  Agent A publishes rule v1 (cache TTL = 60s), then rule v2 (TTL = 300s,
  supersedes v1) into shared collective memory.
  Agent B, a fresh agent with no chat history, recalls the rule.
  resolve_active() drops v1; B answers 300s and shows its source.

--dry-run: fully offline, mock transport replicating the measured Meko
response shapes; safe to record anytime, no quota spent.
Live mode: wire your MCP transport as in pilot_true.py (needs your own
MEKO_API_KEY + MEKO_DATAPACK_ID); record a backup take first.
"""
import argparse
import time

from meko_context import DEFAULT_DATAPACK_ID, MekoContext


def narrate(step, text, pause=0.6):
    print(f"\n[{step}] {text}", flush=True)
    time.sleep(pause)


def mock_transport():
    store = {}

    def fake(name, args):
        if name == "conversation_create":
            return {"id": "conv-demo"}
        if name == "memory_add":
            mid = f"m{len(store) + 1}"
            store[mid] = args["text"]
            return {"results": [{"id": mid}]}
        if name == "memory_promote":
            return {"inserted_ids": list(args["memory_ids"])}
        if name == "datapack_list":
            return [{"datapack_id": DEFAULT_DATAPACK_ID,
                     "datapack_name": "meko_default_datapack"}]
        if name == "knowledgebase_search":
            return {"results": [{"chunk_text": b} for b in store.values()]}
        if name == "context_search":
            return {"results": []}  # measured: promoted rows not returned here
        raise AssertionError(name)

    return fake


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="offline mock transport (use for recording)")
    args = ap.parse_args()
    if not args.dry_run:
        raise SystemExit(
            "Live mode: wire your MCP transport in pilot_true.py first; "
            "record with --dry-run to avoid network flakes on camera.")

    ctx = MekoContext(mock_transport(), agent_id="agentA")
    ctx.ensure_datapack()

    narrate("A", "Agent A publishes rule v1: cache TTL = 60s")
    r1 = ctx.publish(logical_id="rule-cache-v1", kind="rule", status="active",
                     source="agentA", confidence="high", text="cache TTL=60s")
    print("   promoted:", r1["inserted_ids"])

    narrate("A", "Rule changes. Agent A publishes v2: TTL = 300s, supersedes v1")
    r2 = ctx.publish(logical_id="rule-cache-v2", kind="rule", status="active",
                     supersedes="rule-cache-v1", source="agentA",
                     confidence="high", reason="TTL adjusted",
                     text="cache TTL=300s")
    print("   promoted:", r2["inserted_ids"])

    narrate("B", "Agent B (fresh, no history) recalls 'cache TTL'")
    active, dropped = ctx.recall("cache TTL")
    print("   dropped as stale:", dropped)
    for body in active:
        print("   active:", body.replace("\n", " | "))

    assert dropped == ["rule-cache-v1"], dropped
    assert len(active) == 1 and "300s" in active[0], active
    narrate("B", "Answer: TTL = 300s (source: rule v2, v1 filtered as stale)")
    print("\nDemo OK: one active value, stale filtered, "
          "no full history pasted into the prompt.")
    print("Quota ledger:", ctx.ledger.report())


if __name__ == "__main__":
    main()
