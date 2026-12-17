# Demo narration / subtitle script + recording checklist

Conflict shot (matches `demo_replay.py --dry-run` output line for line):

1. [A] "Agent A publishes rule v1: cache TTL = 60s"
   旁白：A 先把规则 v1 写进共享记忆——缓存 TTL 等于 60 秒。
2. [A] "Rule changes. Agent A publishes v2: TTL = 300s, supersedes v1"
   旁白：规则变了。A 不改旧条，而是发 v2：300 秒，并声明 supersedes v1。
   旧条留痕、可审计，新条生效。
3. [B] "Agent B (fresh, no history) recalls 'cache TTL'"
   旁白：B 是全新 agent，没有任何聊天历史，只去共享记忆里召回。
4. Screen shows `dropped as stale: ['rule-cache-v1']` and one active entry.
   旁白：召回层把被 supersede 的 v1 过滤掉，只剩一个有效值。
5. [B] "Answer: TTL = 300s (source: rule v2, v1 filtered as stale)"
   旁白：B 答 300 秒，并能指出出处——不用把整段历史塞进 prompt。
6. Closing card: 15/15 vs 12/15 (raw counts; all 3 differing pairs are the
   rule-change task repeated), context tokens 632 vs 3,721 (constant per arm;
   control = 6 facts + 3 project docs). Sensitivity: control with facts only
   scores 5/5 at 594 tokens. Scripted evaluation, 2026-12-17.
   旁白：正式评测原始计数共享组 15/15、对照组 12/15，差异全部来自规则
   变更任务；上下文 token 632 对 3721。历史短的时候这个优势会消失——
   我们卖的不是省 token，是历史越长、旧值越不会回来捣乱。这是脚本化
   评测口径，不夸大成 LLM 推理结论。

Recording checklist:
- Record the `--dry-run` take first (offline, no quota, no network flakes);
  a live take is backup material only.
- Live mode is not wired into `demo_replay.py` (it exits with a message);
  use `pilot_true.py` for a live take, and check no key/datapack ID is
  visible on screen before recording (IDs are redacted in its prints).
- Keep the honest-limits line in the closing card; do not claim Meko
  detects staleness natively.
- Main line (review-converged): long history + old/new values coexisting is
  where stale filtering pays; do not sell token savings as unconditional.
  Show raw counts and paired composition, no significance claims.
