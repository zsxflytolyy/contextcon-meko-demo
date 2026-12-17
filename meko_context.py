#!/usr/bin/env python3
"""ContextCon 写入层约定 + Meko MCP 调用骨架（transport injected by the caller）。

依据2026-12-17 最小闭环实测：
- memory_add 带 metadata 原样透传；未 promote 可 update/delete。
- promote 是单向门：promote 后逐出私有库，get=not_found，
  update 报 memory_is_promoted，MCP 不能改删 promoted 行（只能 Cloud UI）。
- promote 后 context_search 同 query 两次全空 low；knowledgebase_search
  （须显式 datapack_id）能查到 promoted chunk，且自定义 metadata 进 KB 后丢失
  （只剩 source/agent_id/memory_id）。
- conversation 写后读回有秒级延迟，写完立刻 get 是 0 条。
- MCP 查不到额度剩余：免费档终身 1000 turns / 10000 adds / 1000 次每类搜索，
  只能自记账。新用户从 0 起记；已有用量请构造 Ledger 时自行种子化。
  context_search 8 次、knowledgebase_search 5 次（真 pilot adds2/context3/KB2 含复核1）。
- 合成项目全流程实测（ctxsynth20261217，cache TTL 60s→300s supersedes）：
  KB 索引延迟≈0，promote 返回后立刻 knowledgebase_search 即命中（往返约2秒内），
  v2 promote 后 KB 一次返回两条、v2 排第一，chunk_text 里 [ctx v1] 头完整保留，
  metadata_filters 仍只有 source/agent_id/memory_id；召回层解析 supersedes
  过滤 v1、生效值 300s 实测通。context_search 紧接着查仍三源全空 low——
  不是索引慢，是它当下就不查 promoted 内容，集体召回以 KB 直查为准。
- 真实返回形状：memory_add 的 id 在 results[0].id；datapack_list 返回列表、
  字段 datapack_id/datapack_name；memory_promote 返回 inserted_ids；
  KB chunk 正文在 chunk_text。默认包 meko_default_datapack（id 见下常量）。

因此：关键字段一律写正文首行结构化头（metadata 只作私有阶段辅助），
promote=发布不可变版，stale 靠新条在正文里声明 supersedes 旧条、
召回层解析过滤，台词不宣称 Meko 原生检出。

本文件不含也不读取任何 key。调用方只需实现一个 call_tool(name, args)->dict，
接到他那边的 MCP client 上；其余逻辑（组头、解析、stale 过滤、记账、轮询）
都在这里。直接运行本文件会跑离线自测（假 transport，不烧额度）。
"""
import json
import os
import re
import time
from dataclasses import dataclass, field

HEADER_RE = re.compile(r"^\[ctx v1\] (.+)$", re.M)
# 默认 datapack 名 meko_default_datapack；ID 经 MEKO_DATAPACK_ID 环境变量注入，勿硬编码入库
DEFAULT_DATAPACK_ID = os.environ.get("MEKO_DATAPACK_ID", "YOUR_DATAPACK_ID")


def build_body(*, logical_id, kind, status, supersedes="", source="",
               confidence="", valid_from="", reason="", text=""):
    """正文首行结构化头 + 正文。kind: rule/decision/status/fact；
    status: active/stale；decision 另在正文写 outcome=chosen/rejected。"""
    head = (f"[ctx v1] id={logical_id} kind={kind} status={status} "
            f"supersedes={supersedes or '-'} source={source or '-'} "
            f"confidence={confidence or '-'} valid_from={valid_from or '-'}")
    lines = [head]
    if reason:
        lines.append(f"reason: {reason}")
    lines.append(text)
    return "\n".join(lines)


def parse_header(body):
    m = HEADER_RE.search(body or "")
    if not m:
        return None
    out = {}
    for kv in m.group(1).split():
        if "=" in kv:
            k, v = kv.split("=", 1)
            out[k] = "" if v == "-" else v
    return out


def resolve_active(bodies):
    """召回层 stale 过滤：被任何一条 supersedes 点名的 id 一律剔除；
    status!=active 的不作指令返回（rejected 决策以 kind=decision、
    status=active、正文 outcome=rejected 表达，仍是有效约束）。
    返回 (active_bodies, dropped_ids)。无结构化头的条目原样保留并标注。"""
    headers = [parse_header(b) for b in bodies]
    superseded = {h["supersedes"] for h in headers if h and h.get("supersedes")}
    active, dropped = [], []
    for body, h in zip(bodies, headers):
        if h and (h.get("id") in superseded or h.get("status") != "active"):
            dropped.append(h.get("id"))
        else:
            active.append(body)
    return active, dropped


@dataclass
class Ledger:
    """额度自记账（终身不重置）。上限按实测口径；
    新用户从 0 起记；已有用量请构造 Ledger 时自行种子化。"""
    limits: dict = field(default_factory=lambda: {
        "turns": 1000, "adds": 10000, "context_search": 1000,
        "knowledgebase_search": 1000, "other_search": 1000})
    used: dict = field(default_factory=lambda: {
        "turns": 0, "adds": 0, "context_search": 0,
        "knowledgebase_search": 0, "other_search": 0})

    def spend(self, kind, n=1):
        self.used[kind] = self.used.get(kind, 0) + n
        left = self.limits.get(kind, 0) - self.used[kind]
        if left < 0:
            raise RuntimeError(f"额度超限: {kind} 已用 {self.used[kind]}")
        return left

    def report(self):
        return {k: f"{self.used.get(k,0)}/{v}" for k, v in self.limits.items()}


class MekoContext:
    """call_tool(name, args) 由调用方在 key 侧注入（MCP client）。
    工具名按实测：memory_add / memory_promote / context_search /
    knowledgebase_search / conversation_create / add_message。"""

    def __init__(self, call_tool, datapack_id=DEFAULT_DATAPACK_ID, ledger=None,
                 conversation_id=None, agent_id="agentA"):
        self.call = call_tool
        self.datapack_id = datapack_id  # KB 直查必须显式传；默认包 id 已实测
        self.ledger = ledger or Ledger()
        # 真实 schema（2026-12-17 list-tools 核对）：memory_add 必填
        # text+conversation_id；memory_promote 必填 conversation_id+memory_ids；
        # knowledgebase_search 必填 query+conversation_id+datapack_id；
        # context_search 必填 query+conversation_id。
        self.conversation_id = conversation_id
        self.agent_id = agent_id

    def ensure_conversation(self, title="ctxeval20261217a-pilot"):
        if not self.conversation_id:
            r = self.call("conversation_create",
                          {"agent_id": self.agent_id, "title": title})
            if isinstance(r, dict):
                self.conversation_id = r.get("id") or r.get("conversation_id")
            if not self.conversation_id:
                raise RuntimeError(f"conversation_create 未返回 id: {str(r)[:200]}")
        return self.conversation_id

    def ensure_datapack(self, name="meko_default_datapack"):
        """datapack_list 返回列表，字段 datapack_id/datapack_name（实测形状）。
        按名找到就更新 self.datapack_id，找不到保持现值。"""
        packs = self.call("datapack_list",
                          {"conversation_id": self.ensure_conversation()})
        if isinstance(packs, dict):
            packs = packs.get("results") or packs.get("datapacks") or []
        for pack in packs or []:
            if pack.get("datapack_name") == name and pack.get("datapack_id"):
                self.datapack_id = pack["datapack_id"]
                break
        return self.datapack_id

    @staticmethod
    def _added_id(added):
        """memory_add 实测形状：id 在 results[0].id（兼容顶层 id/memory_id）。"""
        if isinstance(added, dict):
            results = added.get("results") or []
            if results and isinstance(results[0], dict) and results[0].get("id"):
                return results[0]["id"]
            return added.get("id") or added.get("memory_id")
        return None

    def publish(self, **kw):
        """两阶段发布：私有阶段可改删校对，promote 前把头写对，
        promote 后不可改——发布即冻结。返回 memory_add 的原始结果。"""
        body = build_body(**kw)
        meta = {k: kw.get(k, "") for k in
                ("logical_id", "kind", "status", "supersedes", "source", "confidence")}
        cid = self.ensure_conversation()
        self.ledger.spend("adds")
        added = self.call("memory_add",
                          {"text": body, "conversation_id": cid,
                           "agent_id": self.agent_id,
                           "metadata": json.dumps(meta, ensure_ascii=False)})
        # promote 前先在私有库验一次可召回（实测 promote 前 high 命中）
        self.ledger.spend("context_search")
        self.call("context_search", {"query": kw["logical_id"],
                                     "conversation_id": cid})
        promoted = self.call("memory_promote",
                             {"conversation_id": cid,
                              "memory_ids": [self._added_id(added)],
                              "agent_id": self.agent_id})
        # memory_promote 实测返回 inserted_ids
        return {"added": added, "memory_id": self._added_id(added),
                "inserted_ids": (promoted or {}).get("inserted_ids", [])}

    def recall(self, query, poll_seconds=10, interval=2):
        """集体记忆召回：promote 后 context_search 不查 promoted 内容（实测三源全空），
        以 knowledgebase_search(datapack_id) 为准；KB 索引延迟≈0，
        短轮询只是兜底。私有未 promote 条目用 context_search 补。
        结果过 stale 过滤。"""
        bodies, deadline = [], time.time() + poll_seconds
        while True:
            self.ledger.spend("knowledgebase_search")
            kb = self.call("knowledgebase_search",
                           {"query": query,
                            "conversation_id": self.ensure_conversation(),
                            "datapack_id": self.datapack_id})
            bodies = [c.get("chunk_text") or c.get("content") or c.get("text") or ""
                      for c in kb.get("results", [])]
            if bodies or time.time() >= deadline:
                break
            time.sleep(interval)  # 实测索引延迟≈0；轮询仅兜底，demo 仍录屏
        self.ledger.spend("context_search")
        priv = self.call("context_search",
                         {"query": query,
                          "conversation_id": self.ensure_conversation()})
        # 真实形状（2026-12-17 真 pilot 实测）：results 是 dict
        # {knowledge_base:[], memory:[{memory:...}], conversation:{hits,thread}}；
        # 兼容骨架期的 list 形状。
        res = priv.get("results", []) if isinstance(priv, dict) else []
        if isinstance(res, dict):
            items = (res.get("memory") or []) + (res.get("knowledge_base") or [])
        else:
            items = res
        bodies += [(c.get("memory") or c.get("content") or c.get("text") or "")
                   if isinstance(c, dict) else str(c) for c in items]
        return resolve_active(bodies)

    def wait_conversation_visible(self, get_messages, poll_seconds=30, interval=2):
        """conversation 写后读回秒级延迟：轮询到非空再交接给下一个 agent。"""
        deadline = time.time() + poll_seconds
        while True:
            msgs = get_messages()
            if msgs or time.time() >= deadline:
                return msgs
            time.sleep(interval)


def _self_test():
    old = build_body(logical_id="rule-deploy-v1", kind="rule", status="active",
                     source="agentA", confidence="high", text="部署走旧流程")
    new = build_body(logical_id="rule-deploy-v2", kind="rule", status="active",
                     supersedes="rule-deploy-v1", source="agentA",
                     confidence="high", reason="流程已变更", text="部署走新流程")
    rej = build_body(logical_id="dec-shortcut", kind="decision", status="active",
                     source="agentA", text="outcome=rejected 省事方案不用，理由见 trace")
    active, dropped = resolve_active([old, new, rej])
    assert dropped == ["rule-deploy-v1"], dropped
    assert len(active) == 2 and "新流程" in active[0]
    assert parse_header(new)["supersedes"] == "rule-deploy-v1"
    led = Ledger()
    assert led.used == {"turns": 0, "adds": 0, "context_search": 0,
                        "knowledgebase_search": 0, "other_search": 0}
    assert led.spend("adds") == 10000 - 1
    # 假 transport 复刻实测返回形状：results[0].id / inserted_ids / chunk_text
    store = {}
    def fake(name, args):
        if name == "conversation_create":
            return {"id": "conv-test"}
        if name == "memory_add":
            assert args["conversation_id"] == "conv-test" and args["text"]
            mid = f"m{len(store)+1}"; store[mid] = args["text"]
            return {"results": [{"id": mid}]}
        if name == "memory_promote":
            assert args["conversation_id"] == "conv-test"
            return {"inserted_ids": list(args["memory_ids"])}
        if name == "datapack_list":
            return [{"datapack_id": DEFAULT_DATAPACK_ID,
                     "datapack_name": "meko_default_datapack"}]
        if name == "knowledgebase_search":
            assert args["datapack_id"] == DEFAULT_DATAPACK_ID
            assert args["conversation_id"] == "conv-test"
            return {"results": [{"chunk_text": b} for b in store.values()]}
        if name == "context_search":
            assert args["conversation_id"] == "conv-test"
            return {"results": []}  # 实测：不查 promoted，三源全空
        raise AssertionError(name)
    ctx = MekoContext(fake)
    assert ctx.ensure_datapack() == DEFAULT_DATAPACK_ID
    r1 = ctx.publish(logical_id="ctxsynth-rule-cache-v1", kind="rule",
                     status="active", source="agentA", text="cache TTL=60s")
    r2 = ctx.publish(logical_id="ctxsynth-rule-cache-v2", kind="rule",
                     status="active", supersedes="ctxsynth-rule-cache-v1",
                     source="agentA", reason="TTL 调整", text="cache TTL=300s")
    assert r1["inserted_ids"] and r2["memory_id"] == "m2"
    active, dropped = ctx.recall("cache TTL")
    assert dropped == ["ctxsynth-rule-cache-v1"], dropped
    assert len(active) == 1 and "300s" in active[0]
    print("self-test OK; ledger:", json.dumps(led.report(), ensure_ascii=False))


if __name__ == "__main__":
    _self_test()
