"""orchestrator.py -- 业务编排层。

降级规则集中在这里：网关拿不到内容就切规则引擎，绝不把 500 抛给前端。
多轮上下文同样在这里裁剪：只保留最近 MAX_HISTORY 条，超出部分丢弃并标记。
"""
from __future__ import annotations

import os
import time
from typing import Dict, Iterator, List, Optional, Tuple

from llm_gateway import LLMGateway
from rule_engine import KNOWLEDGE, match_knowledge, rule_reply

SYSTEM_PROMPT = (
    "你是启思学习助手，面向数字媒体艺术专业的学生。回答按三步组织："
    "① 先用一句话给出准确的定义（点明关键条件）；"
    "② 再给一个生活或动画中的具体例子，例子必须能对应定义里的关键条件；"
    "③ 全文不超过 150 字，不分点、不写标题。"
    "不确定的事实不要编造，直接说明不确定。"
)

MAX_HISTORY = 6          # 加分题 B：只保留最近 6 条消息
FALLBACK_CHUNK = 6       # 降级时按 6 字一段模拟流式


class Orchestrator:
    def __init__(self) -> None:
        self.llm = LLMGateway()
        self._saved_env = {k: os.environ.get(k) for k in
                           ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")}
        self.metrics = {"calls": 0, "llm_ok": 0, "rule_fallback": 0,
                        "last_latency_ms": None, "last_source": None,
                        "stream_calls": 0, "aborted": 0}

    # ------------------------------------------------------------ 观测
    def _record(self, source: str, latency_ms) -> None:
        self.metrics["calls"] += 1
        if source == "llm":
            self.metrics["llm_ok"] += 1
        else:
            self.metrics["rule_fallback"] += 1
        self.metrics["last_latency_ms"] = latency_ms
        self.metrics["last_source"] = source

    # ------------------------------------------------------------ 供应商切换
    def set_provider(self, provider: str) -> dict:
        """切换供应商：重建网关，无需重启进程。空串表示禁用（走规则引擎）。"""
        if provider and provider == (self._saved_env.get("LLM_PROVIDER") or ""):
            for key, value in self._saved_env.items():
                if value is not None:
                    os.environ[key] = value
        else:
            for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
                os.environ.pop(key, None)
            os.environ["LLM_PROVIDER"] = provider
        self.llm = LLMGateway()
        return self.llm.status()

    # ------------------------------------------------------------ 上下文装配
    def build_messages(self, message: str, history: Optional[List[dict]] = None
                       ) -> Tuple[List[Dict[str, str]], int, bool]:
        """返回 (messages, 实际使用的历史条数, 是否发生截断)。"""
        hist = [m for m in (history or [])
                if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()]
        truncated = len(hist) > MAX_HISTORY
        hist = hist[-MAX_HISTORY:]
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
        msgs += [{"role": m["role"], "content": m["content"]} for m in hist]
        msgs.append({"role": "user", "content": message})
        return msgs, len(hist), truncated

    # ------------------------------------------------------------ 一次性问答
    def answer(self, message: str, learner_id: str = "u_1001",
               temperature: float = 0.7,
               history: Optional[List[dict]] = None) -> Dict[str, object]:
        msgs, used, truncated = self.build_messages(message, history)
        reply = self.llm.chat(msgs, temperature=temperature, max_tokens=400)
        meta = {"history_used": used, "truncated": truncated}
        if reply:
            self._record("llm", self.llm.last_latency_ms)
            return {"reply": reply, "source": "llm", "model": self.llm.model, **meta}
        self._record("rule", None)
        return {"reply": rule_reply(message), "source": "rule",
                "model": "rule-engine", **meta}

    # ------------------------------------------------------------ 流式问答
    def stream_answer(self, message: str, learner_id: str = "u_1001",
                      temperature: float = 0.7,
                      history: Optional[List[dict]] = None,
                      stop_event=None) -> Iterator[dict]:
        """产出 {type: meta|delta|done} 事件，供 SSE 端点直接转发。

        stop_event 由端点持有：客户端断开时置位，这里停止生成并回报 aborted。
        """
        msgs, used, truncated = self.build_messages(message, history)
        self.metrics["stream_calls"] += 1
        yield {"type": "meta", "history_used": used, "truncated": truncated,
               "provider": self.llm.provider or None, "model": self.llm.model or None}

        produced = False
        aborted = False
        for piece in self.llm.chat_stream(msgs, temperature=temperature,
                                          max_tokens=400, stop_event=stop_event):
            if stop_event is not None and stop_event.is_set():
                aborted = True
                break
            produced = True
            yield {"type": "delta", "text": piece}

        # 上游是因为 stop_event 才结束的，同样算中断
        if not aborted and stop_event is not None and stop_event.is_set():
            aborted = True

        if aborted:
            self.metrics["aborted"] += 1
            self._record("llm", self.llm.last_latency_ms)
            yield {"type": "done", "source": "llm", "model": self.llm.model,
                   "ttft_ms": self.llm.last_ttft_ms,
                   "latency_ms": self.llm.last_latency_ms, "aborted": True,
                   "reason": "client disconnected"}
            return

        if produced:
            self._record("llm", self.llm.last_latency_ms)
            yield {"type": "done", "source": "llm", "model": self.llm.model,
                   "ttft_ms": self.llm.last_ttft_ms,
                   "latency_ms": self.llm.last_latency_ms, "aborted": False}
            return

        text = rule_reply(message)
        for i in range(0, len(text), FALLBACK_CHUNK):
            yield {"type": "delta", "text": text[i:i + FALLBACK_CHUNK]}
            time.sleep(0.01)
        self._record("rule", None)
        yield {"type": "done", "source": "rule", "model": "rule-engine",
               "ttft_ms": None, "latency_ms": None, "aborted": False}

    # ------------------------------------------------------------ 导师对话
    def tutor(self, node_id: str, message: str) -> Dict[str, object]:
        item = KNOWLEDGE.get(node_id)
        if item is None:
            return {"reply": f"未找到知识点 {node_id}，请从列表中选择。",
                    "source": "rule", "model": "rule-engine", "refs": []}

        reply = self.llm.chat(
            [{"role": "system",
              "content": f"你是知识点「{item['title']}」的导师。参考：{item['summary']}"},
             {"role": "user", "content": message}],
            temperature=0.3, max_tokens=400)
        if reply:
            return {"reply": reply, "source": "llm", "model": self.llm.model,
                    "refs": [{"title": item["title"], "node_id": node_id}]}
        return {"reply": item["summary"] + "（离线规则模式）", "source": "rule",
                "model": "rule-engine",
                "refs": [{"title": item["title"], "node_id": node_id}]}

    # ------------------------------------------------------------ 连通性自检
    def probe(self) -> Dict[str, object]:
        if not self.llm.enabled:
            return {"ok": False, "error": self.llm.last_error or "gateway disabled"}
        reply = self.llm.chat([{"role": "user", "content": "回复两个字：正常"}],
                              temperature=0.0, max_tokens=16)
        if reply:
            return {"ok": True, "reply": reply,
                    "latency_ms": self.llm.last_latency_ms, "model": self.llm.model}
        return {"ok": False, "error": self.llm.last_error,
                "latency_ms": self.llm.last_latency_ms}
