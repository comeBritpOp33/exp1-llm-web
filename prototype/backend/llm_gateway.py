"""llm_gateway.py -- 多供应商 LLM 网关。

对外只暴露一个 chat()：把各家差异（base_url、模型名、鉴权头）收敛到预设表里，
业务代码只看到 OpenAI 兼容的 messages 数组和 str | None 的返回值。

返回 None 表示调用失败（未配置 / 网络异常 / 429 / 超时），调用方据此降级。
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------- 供应商预设表
PROVIDERS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "dashscope": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
    },
    "custom": {
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "local-model",
    },
}


class LLMGateway:
    """统一对话入口。所有失败都收敛成 None，并把原因记在 last_error。"""

    def __init__(self) -> None:
        self.provider = (os.getenv("LLM_PROVIDER") or "").strip().lower()
        preset = PROVIDERS.get(self.provider, {})
        self.base_url = (os.getenv("LLM_BASE_URL") or preset.get("base_url", "")).rstrip("/")
        self.model = os.getenv("LLM_MODEL") or preset.get("model", "")
        self.api_key = os.getenv("LLM_API_KEY") or ""
        self.timeout = float(os.getenv("LLM_TIMEOUT") or 30)
        self.last_error: Optional[str] = None
        self.last_latency_ms: Optional[float] = None
        self.last_ttft_ms: Optional[float] = None

    # ------------------------------------------------------------ 状态
    @property
    def enabled(self) -> bool:
        """三者齐全才算可用；custom 供应商允许本地无鉴权。"""
        if not (self.provider and self.base_url and self.model):
            return False
        if self.provider != "custom" and not self.api_key:
            return False
        return True

    def status(self) -> Dict[str, Any]:
        return {
            "provider": self.provider or None,
            "model": self.model or None,
            "enabled": self.enabled,
            "base_url": self.base_url or None,
            "last_error": self.last_error,
            "last_latency_ms": self.last_latency_ms,
            "last_ttft_ms": self.last_ttft_ms,
        }

    # ------------------------------------------------------------ 调用
    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 600,
        timeout: Optional[float] = None,
    ) -> Optional[str]:
        if not self.enabled:
            self.last_error = "gateway disabled: missing provider/base_url/model/api_key"
            return None

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        started = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout or self.timeout) as client:
                resp = client.post(f"{self.base_url}/chat/completions",
                                   json=payload, headers=headers)
            self.last_latency_ms = round((time.perf_counter() - started) * 1000, 1)
            if resp.status_code == 429:
                self.last_error = "HTTP 429 rate limited"
                return None
            resp.raise_for_status()
            data = resp.json()
            self.last_ttft_ms = (data.get("usage") or {}).get("ttft_ms")
            content = (data["choices"][0]["message"].get("content") or "").strip()
            if not content:
                self.last_error = "empty completion"
                return None
            self.last_error = None
            return content
        except httpx.TimeoutException:
            self.last_latency_ms = round((time.perf_counter() - started) * 1000, 1)
            self.last_error = "timeout"
            return None
        except httpx.HTTPStatusError as exc:
            self.last_latency_ms = round((time.perf_counter() - started) * 1000, 1)
            self.last_error = f"HTTP {exc.response.status_code}"
            return None
        except Exception as exc:                      # 网络中断、JSON 结构异常等
            self.last_latency_ms = round((time.perf_counter() - started) * 1000, 1)
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None
