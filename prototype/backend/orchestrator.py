"""orchestrator.py -- 业务编排层。

上层只需要 orchestrator.llm（网关实例）与 orchestrator.answer()（带降级的问答）。
降级规则集中在这里：网关返回 None 就切规则引擎，绝不把 500 抛给前端。
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

from llm_gateway import LLMGateway
from rule_engine import KNOWLEDGE, match_knowledge, rule_reply

SYSTEM_PROMPT = "你是启思学习助手，回答简洁、准确，能用生活例子就用一个。"


class Orchestrator:
    def __init__(self) -> None:
        self.llm = LLMGateway()
        # 记住启动时的供应商配置，供切换后恢复
        self._saved_env = {k: os.environ.get(k) for k in
                           ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")}
        # 调用观测：累计次数、成功数、降级数、最近一次耗时
        self.metrics = {"calls": 0, "llm_ok": 0, "rule_fallback": 0,
                        "last_latency_ms": None, "last_source": None}

    def _record(self, source: str, latency_ms) -> None:
        self.metrics["calls"] += 1
        if source == "llm":
            self.metrics["llm_ok"] += 1
        else:
            self.metrics["rule_fallback"] += 1
        self.metrics["last_latency_ms"] = latency_ms
        self.metrics["last_source"] = source

    def set_provider(self, provider: str) -> dict:
        """切换供应商：重建网关，无需重启进程。

        切到空串表示「未配置」，此时禁用网关、走规则引擎；
        切回启动时用过的供应商，则恢复启动时的 base_url / model / key。
        """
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

    # ------------------------------------------------------------ 自由问答
    def answer(self, message: str, learner_id: str = "u_1001",
               temperature: float = 0.7) -> Dict[str, str]:
        """返回 {reply, source, model}；source ∈ {llm, rule}。"""
        reply = self.llm.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": message},
            ],
            temperature=temperature,
            max_tokens=400,
        )
        if reply:
            self._record("llm", self.llm.last_latency_ms)
            return {"reply": reply, "source": "llm", "model": self.llm.model}
        self._record("rule", None)
        return {
            "reply": rule_reply(message),
            "source": "rule",
            "model": "rule-engine",
        }

    # ------------------------------------------------------------ 导师对话（原有）
    def tutor(self, node_id: str, message: str) -> Dict[str, object]:
        item = KNOWLEDGE.get(node_id)
        if item is None:
            return {"reply": f"未找到知识点 {node_id}，请从列表中选择。",
                    "source": "rule", "model": "rule-engine", "refs": []}

        reply = self.llm.chat(
            [
                {"role": "system",
                 "content": f"你是知识点「{item['title']}」的导师。参考：{item['summary']}"},
                {"role": "user", "content": message},
            ],
            temperature=0.3,
            max_tokens=400,
        )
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
                    "latency_ms": self.llm.last_latency_ms,
                    "model": self.llm.model}
        return {"ok": False, "error": self.llm.last_error,
                "latency_ms": self.llm.last_latency_ms}
