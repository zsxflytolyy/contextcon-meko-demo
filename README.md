# Shared Memory Handoff for Multi-Agent Teams (ContextCon entry, draft)

换 agent 不失忆，规则变了也不装作没变过：旧的留痕，新的生效。

Two agents hand off work through a shared collective memory (Meko) instead of
pasting full history into every prompt. The write layer adds what the store
does not natively provide: **versioned facts with `supersedes` links and
stale filtering at recall time**, so a rule change never leaves the old
value competing with the new one. It does **not** claim Meko detects
staleness natively: the header convention and the recall-side filter are
ours, built on measured platform properties (2026-12-17).

## Why

Promoting a memory to the collective store is a one-way door (promoted rows
cannot be edited/deleted via MCP), and custom metadata does not survive into
knowledge-base chunks. So this project:

1. Writes `source / confidence / supersedes / rule_version / stale` into both
   metadata **and** the body text before promoting.
2. Recalls via `knowledgebase_search` with an explicit `datapack_id`.
3. Runs `resolve_active()` at recall: anything superseded by a newer entry
   is dropped, leaving exactly one active value — while the old entry stays
   in the store, auditable, instead of being silently edited or deleted.

## Measured result (scripted evaluation, 2026-12-17)

5 handoff tasks × 3 runs per arm; same extraction logic in both arms.
Full report and raw JSON are in `results/`.

| Arm | Success | Median context tokens |
|---|---|---|
| Shared memory + stale filter | **15/15** | **632** |
| Full history in prompt | 12/15 | 3,721 |

Honest limits: agent B in this run is scripted extraction logic, identical
for both arms, so this measures recall correctness and context cost, not LLM
reasoning. The control arm's failures are the rule-change task, where old
(60s) and new (300s) TTL values coexist in raw history and scripted
extraction picks the stale one. A strong LLM might resolve that from text;
the claim here is narrower — structured stale filtering removes the
ambiguity deterministically, and context cost stays flat as history grows
(632 vs 3,721 tokens here, ~5.9×, both constant per arm so P50=P90).
Sensitivity (see `results/supplementary-analysis-20261217.md`): removing
pilot contamination leaves the shared arm unchanged (~515 tokens); a
facts-only control scores 5/5 at 594 tokens, so the advantage depends on
long, mixed history and is not claimed for short history or strong LLMs.
All 3 differing success pairs are the rule-change task repeated; raw counts
only, no significance claim. Repeat questions were 0 in both arms (the
scripted agent never asks), reported as-is.

## Layout

- `meko_context.py` — write/recall layer: body builder, `resolve_active`
  stale filter, quota ledger, offline mock transport with self-tests.
  Transport is injected by the caller (`call_tool(name, args)`); no key is
  read or stored here.
- `acceptance_tasks.py` — five handoff tasks (rule change, rejected route,
  bug handoff, research-to-implementation, state handoff) with blind scoring
  that looks only at artifacts and tool records. Offline self-test included.
- `formal_eval.py` — the 5-task × 3-run evaluation harness (live; spends
  real Meko quota: 6 adds / 6 promotes / 15 KB searches).
- `pilot_true.py` — minimal live pilot: publish rule v1 → v2 supersedes →
  recall → stale filter leaves only v2.
- `demo_replay.py` — narrated two-agent replay for screen recording;
  `--dry-run` runs fully offline against the mock transport.
- `DEMO.md` — narration/subtitle script and recording checklist.
- `results/` — the 2026-12-17 formal-eval report and raw JSON.

## Run

```bash
python3 meko_context.py          # offline self-tests, no key needed
python3 acceptance_tasks.py      # offline self-test
python3 demo_replay.py --dry-run # offline demo replay, no quota spent
# Live runs need your own Meko API key + datapack + MCP client helper:
export MEKO_API_KEY=<your key>
export MEKO_DATAPACK_ID=<your datapack id>
export MEKO_MCP_CLIENT=<path to an MCP client helper>
python3 pilot_true.py
# formal_eval.py additionally reads the control-arm history docs from
# $CONTEXTON_HISTORY_DIR (not included in this repo).
```

Never commit a real API key or datapack ID; both are injected via the
environment. No credentials or personal data are included in this repository.
License: to be confirmed by the author before publication. Recommendation:
MIT (permissive, matches the hackathon/demo intent and Meko's Apache-2.0
ecosystem expectations for sample code; Apache-2.0 is the alternative if an
explicit patent grant is wanted). No LICENSE file is included until the
author confirms.
