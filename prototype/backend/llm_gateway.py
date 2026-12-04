"""llm_gateway.py -- 多供应商 LLM 网关。

对外暴露两个入口：
  chat()        -> str | None     一次性返回
  chat_stream() -> Iterator[str]  逐段返回（SSE 增量）

返回值/异常都收敛到「拿不到内容」这一种情形，调用方据此降级。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Iterator, List, Optional

import httpx
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------- 供应商预设表
PROVIDERS: Dict[str, Dict[str, Any]] = {
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "dashscope": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "model": "qwen-plus"},
    "custom": {"base_url": "http://127.0.0.1:8080/v1", "model": "local-model"},
}


class LLMGateway:
    """统一对话入口。所有失败都收敛成「无内容」，并把原因记在 last_error。"""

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

    # ------------------------------------------------------------ 公共装配
    def _prepare(self, messages, temperature, max_tokens):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        return f"{self.base_url}/chat/completions", payload, headers

    def _guard(self) -> bool:
        if not self.enabled:
            self.last_error = "gateway disabled: missing provider/base_url/model/api_key"
            return False
        return True

    # ------------------------------------------------------------ 一次性调用
    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 600,
        timeout: Optional[float] = None,
    ) -> Optional[str]:
        if not self._guard():
            return None
        url, payload, headers = self._prepare(messages, temperature, max_tokens)
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout or self.timeout) as client:
                resp = client.post(url, json=payload, headers=headers)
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
            self.last_error = "timeout"
            return None
        except httpx.HTTPStatusError as exc:
            self.last_error = f"HTTP {exc.response.status_code}"
            return None
        except Exception as exc:                      # 网络中断、JSON 结构异常等
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    # ------------------------------------------------------------ 流式调用
    def chat_stream(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 600,
        timeout: Optional[float] = None,
        stop_event=None,
    ) -> Iterator[str]:
        """逐段产出增量文本；上游异常时把原因写进 last_error 并结束生成器。

        stop_event 被置位时立刻停止读取并关闭上游连接，避免客户端走后还在空转。
        """
        if not self._guard():
            return
        url, payload, headers = self._prepare(messages, temperature, max_tokens)
        payload["stream"] = True
        started = time.perf_counter()
        self.last_ttft_ms = None
        self.last_error = None
        try:
            with httpx.Client(timeout=timeout or self.timeout) as client:
                with client.stream("POST", url, json=payload, headers=headers) as resp:
                    if resp.status_code == 429:
                        self.last_error = "HTTP 429 rate limited"
                        return
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if stop_event is not None and stop_event.is_set():
                            self.last_error = "aborted by client"
                            break
                        if not line:
                            continue
                        if line.startswith("data: "):
                            chunk = line[6:].strip()
                        elif line.startswith("data:"):
                            chunk = line[5:].strip()
                        else:
                            continue
                        if chunk == "[DONE]":
                            break
                        try:
                            data = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue
                        choices = data.get("choices") or [{}]
                        piece = (choices[0].get("delta") or {}).get("content")
                        if piece:
                            if self.last_ttft_ms is None:
                                self.last_ttft_ms = round(
                                    (time.perf_counter() - started) * 1000, 1)
                            yield piece
        except httpx.TimeoutException:
            self.last_error = "timeout"
        except httpx.HTTPStatusError as exc:
            self.last_error = f"HTTP {exc.response.status_code}"
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
        finally:
            self.last_latency_ms = round((time.perf_counter() - started) * 1000, 1)
