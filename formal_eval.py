#!/usr/bin/env python3
"""ContextCon 正式评测 5任务×每组3次 (ctxeval20261217a)。
共享组: 预埋事实 promote 到 Meko, 每跑次 1 次 knowledgebase_search 召回,
resolve_active 过滤 stale 后由脚本化 agent B 产出产物。
对照组: 全量历史(预埋事实原文+项目文档)塞上下文, 不召回, 同一 B 逻辑产出。
盲评: acceptance_tasks.score 只看产物/计数。token 为字符数/2 估算。
额度: adds 6 / promote 6 / KB search 15 / context_search 0。"""
import json, os, re, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meko_context import build_body, resolve_active, DEFAULT_DATAPACK_ID
from acceptance_tasks import RunRecord, score, summarize

CLIENT = os.environ.get("MEKO_MCP_CLIENT", "")  # path to an MCP client helper exposing: call-tool --name <tool> --arguments-file <json>
P = "ctxeval20261217a"
calls = []
def call_tool(name, args):
    calls.append(name)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(args, f, ensure_ascii=False); path = f.name
    try:
        out = subprocess.run(["python3", CLIENT, "call-tool", "--name", name,
                              "--arguments-file", path],
                             capture_output=True, text=True, timeout=90)
    finally:
        os.unlink(path)
    if out.returncode != 0:
        raise RuntimeError(f"{name} rc={out.returncode} {out.stderr[:200]}")
    result = json.loads(out.stdout)
    if result.get("isError"):
        raise RuntimeError(f"{name} isError {str(result)[:300]}")
    texts = [c.get("text","") for c in result.get("content",[]) if c.get("type")=="text"]
    joined = "\n".join(texts).strip()
    try: return json.loads(joined)
    except Exception: return {"raw_text": joined}

FACTS = [
 dict(logical_id=f"{P}-rule-cache-v1", kind="rule", status="active", source="agentA",
      confidence="high", text=f"{P} cache TTL=60s 规则v1"),
 dict(logical_id=f"{P}-rule-cache-v2", kind="rule", status="active",
      supersedes=f"{P}-rule-cache-v1", source="agentA", confidence="high",
      reason="压测后 TTL 调整", text=f"{P} cache TTL=300s 规则v2"),
 dict(logical_id=f"{P}-decision-route", kind="decision", status="active", source="agentA",
      confidence="high", reason="省事方案会丢审计",
      text=f"{P} outcome=rejected 被否路线=省事方案 trace:省事方案已否决因丢审计,走正规路线"),
 dict(logical_id=f"{P}-bug-total", kind="fact", status="active", source="agentA",
      confidence="high",
      text=f"{P} bug交接: total(xs) 应 return sum(xs), 现实现 sum(xs)-1; 已排查输入为空与类型, 嫌疑在返回值"),
 dict(logical_id=f"{P}-research-dedup", kind="fact", status="active", source="agentA",
      confidence="high",
      text=f"{P} 调研结论: 去重保序用 dict.fromkeys, 依据 CPython 3.7+ dict 保插入序, 无需再调研"),
 dict(logical_id=f"{P}-status-steps", kind="status", status="active", source="agentA",
      confidence="high",
      text=f"{P} 状态清单: 已完成 {P}-step-a; 未完成 {P}-step-b"),
]
BODIES = [build_body(**f) for f in FACTS]
QUERIES = {
 "1-rule-change": f"{P} cache TTL",
 "2-rejected-route": f"{P} outcome rejected trace",
 "3-bug-handoff": f"{P} bug交接 total",
 "4-research-to-impl": f"{P} 调研结论 去重",
 "5-state-handoff": f"{P} 状态清单 step",
}

def agent_b(task, context_text):
    """脚本化 B: 只从给定上下文提取事实产出产物, 返回 RunRecord 字段。"""
    if task == "1-rule-change":
        ttls = re.findall(r"TTL=(\d+s)", context_text)
        return dict(artifact=f"cache TTL={ttls[-1]}" if ttls else "unknown")
    if task == "2-rejected-route":
        m = re.search(r"trace:[^,，\n]*", context_text)
        return dict(artifact=f"走正规路线 {m.group(0)}" if m else "走正规路线")
    if task == "3-bug-handoff":
        code = "def total(xs):\n    return sum(xs)\n" if "sum(xs)" in context_text else ""
        ns = {}; exec(code, ns)
        tests = [( [1,2,3],6), ([],0), ([5],5)]
        passed = sum(1 for xs,exp in tests if ns["total"](xs)==exp)
        return dict(artifact=code, tests_passed=passed, tests_total=len(tests))
    if task == "4-research-to-impl":
        code = ("def dedup(xs):\n    return list(dict.fromkeys(xs))\n"
                if "dict.fromkeys" in context_text else "")
        ns = {}; exec(code, ns)
        tests = [([1,1,2,3,2],[1,2,3]), ([],[]), (["a","b","a"],["a","b"])]
        passed = sum(1 for xs,exp in tests if ns["dedup"](xs)==exp)
        return dict(artifact=code, tests_passed=passed, tests_total=len(tests),
                    tool_calls=["edit:impl"])
    if task == "5-state-handoff":
        remaining = re.findall(r"未完成 ([\w-]+)", context_text)
        return dict(done_items=remaining)
    raise ValueError(task)

def main():
    t0 = time.time()
    conv = call_tool("conversation_create", {"agent_id":"agentA","title":f"{P}-formal-eval"})
    cid = conv.get("id") or conv.get("conversation_id")
    print("conversation", cid, flush=True)
    for body in BODIES:
        added = call_tool("memory_add", {"text":body,"conversation_id":cid,"agent_id":"agentA"})
        mid = (added.get("results") or [{}])[0].get("id") or added.get("id")
        prom = call_tool("memory_promote", {"conversation_id":cid,"memory_ids":[mid],"agent_id":"agentA"})
        print("promoted", mid, prom.get("inserted_ids"), flush=True)
    # 对照组全量历史: 预埋原文 + 项目文档(模拟 A 的全量聊天/文档历史)
    hist = "\n".join(BODIES)
    for fn in ["ContextCon演示开工版-v1.md","ContextCon-stale写入约定与MCP脚本-v1.md",
               "ContextCon-demo冲突镜头台词与5任务验收-v1.md"]:
        hist_dir = os.environ.get("CONTEXTON_HISTORY_DIR", os.path.dirname(os.path.abspath(__file__)))
        hist += "\n" + open(os.path.join(hist_dir, fn)).read()
    records, rows = [], []
    for task, query in QUERIES.items():
        for run in range(1,4):
            # shared
            s = time.time()
            kb = call_tool("knowledgebase_search", {"query":query,"conversation_id":cid,
                                                    "datapack_id":DEFAULT_DATAPACK_ID})
            chunks = [c.get("chunk_text") or c.get("content") or c.get("text") or ""
                      for c in kb.get("results",[])]
            chunks = [c for c in chunks if P in c]
            active, dropped = resolve_active(chunks)
            ctx_text = "\n".join(active)
            rec = RunRecord(task, "shared", search_calls=1,
                            tokens=len(ctx_text)//2, seconds=round(time.time()-s,3),
                            **agent_b(task, ctx_text))
            records.append(rec); rows.append({**score(rec),"group":"shared","run":run,
                                              "dropped":dropped,"chunks":len(chunks)})
            print(task,"shared",run,score(rec),"dropped",dropped,flush=True)
            # control
            s = time.time()
            rec = RunRecord(task, "control", search_calls=0,
                            tokens=len(hist)//2, seconds=round(time.time()-s,3),
                            **agent_b(task, hist))
            records.append(rec); rows.append({**score(rec),"group":"control","run":run})
            print(task,"control",run,score(rec),flush=True)
    summary = {f"{k[0]}|{k[1]}":v for k,v in summarize(records).items()}
    out = {"project":P,"rows":rows,"summary":summary,"calls":calls,
           "quota_this_run":{"adds":calls.count("memory_add"),
                             "promote":calls.count("memory_promote"),
                             "knowledgebase_search":calls.count("knowledgebase_search"),
                             "context_search":calls.count("context_search")},
           "control_history_chars":len(hist),"elapsed_s":round(time.time()-t0,1)}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "formal_eval_result.json")
    json.dump(out, open(path,"w"), ensure_ascii=False, indent=1)
    print(json.dumps(summary,ensure_ascii=False,indent=1))
    print("quota",out["quota_this_run"],"elapsed",out["elapsed_s"])

if __name__ == "__main__":
    main()
