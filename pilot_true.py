#!/usr/bin/env python3
"""ContextCon 真 pilot 1 轮（ctxeval20261217a-pilot 前缀隔离，不计正式结果）。
消耗：adds 2 / context_search 3 / knowledgebase_search 1（KB 空才轮询，最多再2）/ promote 2。
transport 走 MEKO_MCP_CLIENT 指向的 MCP client helper（真实 schema 已在 meko_context.py 适配）。"""
import json, subprocess, sys, tempfile, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meko_context import MekoContext, Ledger, resolve_active

CLIENT = os.environ.get("MEKO_MCP_CLIENT", "")  # path to an MCP client helper: call-tool --name <tool> --arguments-file <json>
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
    print(f"[{name}] rc={out.returncode} out={out.stdout.strip()[:600]} err={out.stderr.strip()[:200]}", flush=True)
    if out.returncode != 0:
        raise RuntimeError(f"{name} failed rc={out.returncode}")
    result = json.loads(out.stdout)
    if result.get("isError"):
        raise RuntimeError(f"{name} isError: {str(result)[:400]}")
    texts = [c.get("text","") for c in result.get("content",[]) if c.get("type")=="text"]
    joined = "\n".join(texts).strip()
    try:
        return json.loads(joined)
    except Exception:
        return {"raw_text": joined, "structured": result.get("structuredContent")}

ctx = MekoContext(call_tool)
cid = ctx.ensure_conversation(title="ctxeval20261217a-pilot")
print("conversation_id: <redacted>")
ctx.ensure_datapack(); print("datapack_id: <redacted>")
P = "ctxeval20261217a-pilot"
r1 = ctx.publish(logical_id=f"{P}-rule-cache-v1", kind="rule", status="active",
                 source="agentA", confidence="high",
                 text=f"{P} cache TTL=60s (pilot v1)")
print("publish v1 memory_id:", r1["memory_id"], "inserted:", r1["inserted_ids"])
r2 = ctx.publish(logical_id=f"{P}-rule-cache-v2", kind="rule", status="active",
                 supersedes=f"{P}-rule-cache-v1", source="agentA", confidence="high",
                 reason="pilot TTL 调整", text=f"{P} cache TTL=300s (pilot v2)")
print("publish v2 memory_id:", r2["memory_id"], "inserted:", r2["inserted_ids"])
active, dropped = ctx.recall(f"{P} cache TTL", poll_seconds=6, interval=3)
pilot_active = [b for b in active if P in b]
print("recall dropped:", dropped)
print("recall pilot active count:", len(pilot_active))
for b in pilot_active: print("ACTIVE:", b[:300].replace("\n"," | "))
print("calls:", calls)
print("ledger:", json.dumps(ctx.ledger.report(), ensure_ascii=False))
ok = (f"{P}-rule-cache-v1" in dropped and any("300s" in b for b in pilot_active)
      and not any("TTL=60s" in b for b in pilot_active))
print("PILOT_OK" if ok else "PILOT_CHECK_NEEDED")
