import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

/**
 * FreeChat —— 自由问答弹窗
 * - 回车发送；发送中禁用并显示「思考中…」
 * - 默认走 SSE 流式（/api/chat/stream），可随时「停止」
 * - 携带最近 6 条历史；服务端截断时在界面上提示
 * - 失败展示 error.message，并提供「重试」
 * - 助手消息旁标注来源：模型名，或「规则引擎」
 */
export default function FreeChat({ open, onClose, onStatus }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [lastQuestion, setLastQuestion] = useState("");
  const [truncated, setTruncated] = useState(false);
  const [streamMode, setStreamMode] = useState(true);
  const [elapsed, setElapsed] = useState(null);
  const listRef = useRef(null);
  const abortRef = useRef(null);

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, sending, error]);

  if (!open) return null;

  function buildHistory() {
    // 把已完成的消息整段交给服务端，由服务端裁剪到最近 6 条并回报 truncated，
    // 前端据此在界面上提示「已截断」，避免客户端悄悄丢弃历史。
    const done = messages.filter((m) => m.role && m.text);
    return done.slice(-20).map((m) => ({ role: m.role, content: m.text }));
  }

  async function send(text) {
    const q = (text ?? input).trim();
    if (!q || sending) return;
    setError("");
    setTruncated(false);
    setElapsed(null);
    setLastQuestion(q);
    const history = buildHistory();
    setMessages((prev) => [...prev, { role: "user", text: q }]);
    setInput("");
    setSending(true);
    const started = performance.now();

    try {
      if (streamMode) {
        await sendStream(q, history, started);
      } else {
        await sendOnce(q, history, started);
      }
    } catch (err) {
      setError(err.message || "请求失败");
    } finally {
      setSending(false);
      abortRef.current = null;
    }
  }

  async function sendOnce(q, history, started) {
    const data = await api("/api/chat", "POST", { message: q, learner_id: "u_1001", history });
    setTruncated(!!data.truncated);
    setElapsed(Math.round(performance.now() - started));
    setMessages((prev) => [
      ...prev,
      { role: "assistant", text: data.reply, source: data.source, model: data.model },
    ]);
    onStatus?.({ source: data.source, model: data.model });
  }

  async function sendStream(q, history, started) {
    const controller = new AbortController();
    abortRef.current = controller;

    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: q, learner_id: "u_1001", history }),
      signal: controller.signal,
    });
    if (!resp.ok) {
      const text = await resp.text();
      let detail = `HTTP ${resp.status}`;
      try {
        detail = JSON.parse(text).detail || detail;
      } catch {
        /* 保持默认 */
      }
      throw new Error(detail);
    }

    // 先插入一条空的助手消息，边收边填
    setMessages((prev) => [...prev, { role: "assistant", text: "", source: "llm", model: "", streaming: true }]);

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let acc = "";
    let firstCharMs = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        const line = part.trim();
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (payload === "[DONE]") continue;
        let evt;
        try {
          evt = JSON.parse(payload);
        } catch {
          continue;
        }
        if (evt.type === "meta") {
          if (evt.truncated) setTruncated(true);
        } else if (evt.type === "delta") {
          if (firstCharMs === null) firstCharMs = Math.round(performance.now() - started);
          acc += evt.text;
          setMessages((prev) => {
            const copy = [...prev];
            const last = copy[copy.length - 1];
            copy[copy.length - 1] = { ...last, text: acc };
            return copy;
          });
        } else if (evt.type === "done") {
          setElapsed(Math.round(performance.now() - started));
          setMessages((prev) => {
            const copy = [...prev];
            const last = copy[copy.length - 1];
            copy[copy.length - 1] = {
              ...last,
              streaming: false,
              source: evt.source,
              model: evt.model,
              ttft: firstCharMs,
            };
            return copy;
          });
          onStatus?.({ source: evt.source, model: evt.model });
        }
      }
    }
  }

  function stop() {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
      setSending(false);
      setMessages((prev) => {
        const copy = [...prev];
        const last = copy[copy.length - 1];
        if (last && last.streaming) {
          copy[copy.length - 1] = { ...last, streaming: false, aborted: true };
        }
        return copy;
      });
    }
  }

  function onKeyDown(e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  }

  return (
    <div className="fc-mask" onClick={onClose}>
      <div className="fc-panel" onClick={(e) => e.stopPropagation()}>
        <header className="fc-head">
          <div>
            <strong>自由问答</strong>
            <span className="fc-sub">不绑定知识点，直接问</span>
          </div>
          <label className="fc-mode">
            <input
              type="checkbox"
              checked={streamMode}
              onChange={(e) => setStreamMode(e.target.checked)}
            />
            流式
          </label>
          <button className="fc-close" onClick={onClose} aria-label="关闭">×</button>
        </header>

        <div className="fc-list" ref={listRef}>
          {messages.length === 0 && (
            <p className="fc-empty">试试问：“用生活例子解释什么是收敛。”</p>
          )}
          {truncated && (
            <div className="fc-note">上下文超过 6 条，已自动截断，仅发送最近 6 条</div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`fc-row ${m.role}`}>
              <div className={`fc-bubble${m.streaming ? " streaming" : ""}`}>
                {m.text}
                {m.streaming && <span className="caret">▍</span>}
              </div>
              {m.role === "assistant" && !m.streaming && (
                <span className={`fc-tag ${m.source}`}>
                  {m.source === "llm" ? m.model : "规则引擎"}
                  {m.aborted ? " · 已中断" : ""}
                  {m.ttft ? ` · 首字 ${(m.ttft / 1000).toFixed(2)} s` : ""}
                </span>
              )}
            </div>
          ))}
          {sending && !abortRef.current && (
            <div className="fc-row assistant">
              <div className="fc-bubble dim">思考中…</div>
            </div>
          )}
          {error && (
            <div className="fc-error">
              <span>{error}</span>
              <button onClick={() => send(lastQuestion)}>重试</button>
            </div>
          )}
        </div>

        <div className="fc-input">
          <input
            value={input}
            placeholder="输入问题，回车发送（Shift+Enter 换行）"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={sending}
          />
          {sending ? (
            <button className="stop" onClick={stop}>停止</button>
          ) : (
            <button onClick={() => send()} disabled={!input.trim()}>发送</button>
          )}
        </div>
        {elapsed !== null && (
          <div className="fc-foot">本轮整段耗时 {(elapsed / 1000).toFixed(2)} s</div>
        )}
      </div>
    </div>
  );
}
