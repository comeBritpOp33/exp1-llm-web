"""main.py -- FastAPI 入口。

原有接口：GET /api/llm/status、POST /api/llm/test、POST /api/learn
本实验新增：POST /api/chat（自由问答，带降级与多轮上下文）
           POST /api/chat/stream（SSE 流式问答）
           GET  /api/metrics、POST /api/config/provider（加分题 C、D）
"""
from __future__ import annotations

import json
import os
import time
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from orchestrator import Orchestrator

app = FastAPI(title="启思学习助手 API", version="1.1.0", docs_url=None, redoc_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

orchestrator = Orchestrator()


# ---------------------------------------------------------------- 请求模型
class LLMTestReq(BaseModel):
    prompt: str = "回复两个字：正常"


class LearnReq(BaseModel):
    node_id: str
    message: str = ""


class ChatReq(BaseModel):
    learner_id: str = "u_1001"
    message: str = Field(default="")
    temperature: float = 0.7
    history: Optional[List[dict]] = None


# ---------------------------------------------------------------- 网关
@app.get("/api/llm/status")
def llm_status():
    return orchestrator.llm.status()


@app.post("/api/llm/test")
def llm_test(req: LLMTestReq):
    started = time.perf_counter()
    reply = orchestrator.llm.chat([{"role": "user", "content": req.prompt}],
                                  temperature=0.0, max_tokens=32)
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    if reply:
        return {"ok": True, "reply": reply, "latency_ms": elapsed,
                "model": orchestrator.llm.model}
    return {"ok": False, "error": orchestrator.llm.last_error, "latency_ms": elapsed}


# ---------------------------------------------------------------- 原有导师对话
@app.post("/api/learn")
def learn(req: LearnReq):
    if not req.node_id:
        raise HTTPException(status_code=400, detail="缺少知识点 node_id")
    return orchestrator.tutor(req.node_id, req.message)


# ---------------------------------------------------------------- 新增：自由问答
@app.post("/api/chat")
def chat(req: ChatReq):
    msg = (req.message or "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="消息不能为空")

    temperature = min(max(req.temperature, 0.0), 2.0)
    result = orchestrator.answer(msg, learner_id=req.learner_id,
                                 temperature=temperature, history=req.history)
    result["temperature"] = temperature
    result["latency_ms"] = orchestrator.llm.last_latency_ms
    result["ttft_ms"] = orchestrator.llm.last_ttft_ms
    return result


# ---------------------------------------------------------------- 加分题 A：流式问答
@app.post("/api/chat/stream")
def chat_stream(req: ChatReq):
    msg = (req.message or "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="消息不能为空")

    temperature = min(max(req.temperature, 0.0), 2.0)

    def sse():
        for event in orchestrator.stream_answer(
                msg, learner_id=req.learner_id,
                temperature=temperature, history=req.history):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- 加分题：观测与切换
class ProviderReq(BaseModel):
    provider: str


@app.get("/api/metrics")
def metrics():
    m = dict(orchestrator.metrics)
    m["provider"] = orchestrator.llm.provider or None
    m["model"] = orchestrator.llm.model or None
    return m


@app.post("/api/config/provider")
def set_provider(req: ProviderReq):
    name = (req.provider or "").strip().lower()
    if name not in ("deepseek", "openai", "dashscope", "custom", ""):
        raise HTTPException(status_code=400, detail="未知供应商")
    return orchestrator.set_provider(name)


# ---------------------------------------------------------------- 文档页（本地静态资源）
@app.get("/docs", include_in_schema=False)
def custom_docs():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title + " · API 文档",
        swagger_js_url="/app/docs-assets/swagger-ui-bundle.js",
        swagger_css_url="/app/docs-assets/swagger-ui.css",
        swagger_favicon_url="/app/docs-assets/favicon-32x32.png",
    )


# ---------------------------------------------------------------- 静态页面
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
if os.path.isdir(STATIC_DIR):
    app.mount("/app", StaticFiles(directory=STATIC_DIR, html=True), name="app")
