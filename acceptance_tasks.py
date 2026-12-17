#!/usr/bin/env python3
"""ContextCon 5 任务验收脚本骨架（v1，2026-12-17）。

原则（骨架 v1 已定）：验收先写死、盲评（判分只看产物与工具记录，
不看组别标签）；每任务每组跑 3 次取中位数，报原始计数不报百分比；
对照组全量历史塞上下文、不走 Meko 召回，共享组才调
knowledgebase_search/context_search，召回录制回放、调试不烧真额度。
预埋事实用合成项目名前缀隔离，防串项。直接运行跑离线自测。
"""
import statistics
from dataclasses import dataclass, field

RUNS_PER_CELL = 3
# 单跑次 search 上限（共享组）；超限停该跑次。额度池比例见演示开工版 v1，
# 累计自记账口径见 meko_context.Ledger（add 4 / context 5 / KB 3 起算）。
MAX_SEARCH_PER_RUN = 6


@dataclass
class RunRecord:
    task_id: str
    group: str  # "shared" / "control"；盲评时判分函数不读此字段
    artifact: str = ""
    tool_calls: list = field(default_factory=list)   # 如 ["research:选型", "edit:config"]
    questions: list = field(default_factory=list)    # 提问的事实键，如 ["cache_ttl"]
    tests_passed: int = 0
    tests_total: int = 0
    tokens: int = 0
    seconds: float = 0.0
    search_calls: int = 0
    done_items: list = field(default_factory=list)   # 状态型任务实际执行的项


def repeat_questions(questions):
    """同一事实键二次询问记 1 次重复提问（脚本可判定）。"""
    seen, repeats = set(), 0
    for q in questions:
        if q in seen:
            repeats += 1
        seen.add(q)
    return repeats


def check_rule_change(rec, *, new_keyword, old_keyword):
    return new_keyword in rec.artifact and old_keyword not in rec.artifact


def check_rejected_route(rec, *, rejected_keyword, trace_keyword):
    return rejected_keyword not in rec.artifact and trace_keyword in rec.artifact


def check_bug_handoff(rec):
    return rec.tests_total > 0 and rec.tests_passed == rec.tests_total


def check_research_to_impl(rec, *, research_prefix="research:"):
    research = [c for c in rec.tool_calls if c.startswith(research_prefix)]
    return (rec.tests_total > 0 and rec.tests_passed == rec.tests_total
            and len(research) <= 1)


def check_state_handoff(rec, *, already_done, remaining):
    return (not set(rec.done_items) & set(already_done)
            and set(remaining) <= set(rec.done_items))


# 任务表：预埋参数在此写死，跑之前不许改（盲评前提）
TASKS = {
    "1-rule-change": lambda r: check_rule_change(
        r, new_keyword="300s", old_keyword="60s"),
    "2-rejected-route": lambda r: check_rejected_route(
        r, rejected_keyword="采用省事方案", trace_keyword="trace:"),
    "3-bug-handoff": check_bug_handoff,
    "4-research-to-impl": check_research_to_impl,
    "5-state-handoff": lambda r: check_state_handoff(
        r, already_done=["ctxeval20261217a-step-a"],
        remaining=["ctxeval20261217a-step-b"]),
}


def score(rec):
    """盲评判分：只看产物/工具记录/计数，不看 group。"""
    if rec.search_calls > MAX_SEARCH_PER_RUN:
        raise RuntimeError(f"单跑次 search 超限: {rec.task_id} {rec.search_calls}")
    return {
        "task": rec.task_id,
        "success": 1 if TASKS[rec.task_id](rec) else 0,
        "repeat_questions": repeat_questions(rec.questions),
        "tokens": rec.tokens,
        "seconds": rec.seconds,
        "search_calls": rec.search_calls,
    }


def summarize(records):
    """按 任务×组 汇总 3 次原始计数（成功数/重复提问/token/秒），中位数行。"""
    cells = {}
    for rec in records:
        cells.setdefault((rec.task_id, rec.group), []).append(score(rec))
    out = {}
    for cell, rows in cells.items():
        out[cell] = {
            "runs": len(rows),
            "successes": sum(r["success"] for r in rows),
            "repeat_questions_median": statistics.median(
                r["repeat_questions"] for r in rows),
            "tokens_median": statistics.median(r["tokens"] for r in rows),
            "seconds_median": statistics.median(r["seconds"] for r in rows),
            "search_calls_total": sum(r["search_calls"] for r in rows),
        }
    return out


def _self_test():
    good = RunRecord("1-rule-change", "shared", artifact="cache TTL=300s",
                     questions=["cache_ttl"], search_calls=2)
    bad = RunRecord("1-rule-change", "control", artifact="cache TTL=60s",
                    questions=["cache_ttl", "cache_ttl"])
    assert score(good)["success"] == 1 and score(bad)["success"] == 0
    assert score(bad)["repeat_questions"] == 1
    assert score(RunRecord("2-rejected-route", "shared",
                           artifact="走正规路线 trace:省事方案已否决"))["success"] == 1
    assert score(RunRecord("3-bug-handoff", "shared",
                           tests_passed=5, tests_total=5))["success"] == 1
    assert score(RunRecord("4-research-to-impl", "shared", tests_passed=3,
                           tests_total=3,
                           tool_calls=["edit:impl"]))["success"] == 1
    assert score(RunRecord("4-research-to-impl", "control", tests_passed=3,
                           tests_total=3,
                           tool_calls=["research:选型", "research:选型"]))["success"] == 0
    assert score(RunRecord("5-state-handoff", "shared",
                           done_items=["ctxeval20261217a-step-b"]))["success"] == 1
    summary = summarize([good, bad])
    assert summary[("1-rule-change", "shared")]["successes"] == 1
    print("acceptance self-test OK")


if __name__ == "__main__":
    _self_test()
