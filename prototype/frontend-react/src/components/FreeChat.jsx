import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

/**
 * FreeChat —— 自由问答弹窗（实验一新增组件）
 * - 回车发送，发送中禁用按钮并显示“思考中…”
 * - 消息区分用户 / 助手，自动滚到底部
 * - 失败展示 error.message，并提供「重试」
 * - 助手消息旁标注来源：模型名，或「规则引擎」
 */
export default function FreeChat({ open, onClose, onStatus }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [lastQuestion, setLastQuestion] = useState("");
  const listRef = useRef(null);

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, sending, error]);

  if (!open) return null;

  async function send(text) {
    const q = (text ?? input).trim();
    if (!q || sending) return;
    setError("");
    setLastQuestion(q);
    setMessages((prev) => [...prev, { role: "user", text: q }]);
    setInput("");
    setSending(true);
    try {
      const data = await api("/api/chat", "POST", { message: q, learner_id: "u_1001" });
      setMessages((prev) => [
        ...prev,
        { role: "assistant", text: data.reply, source: data.source, model: data.model },
      ]);
      onStatus?.({ source: data.source, model: data.model });
    } catch (err) {
      setError(err.message || "请求失败");
    } finally {
      setSending(false);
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
          <button className="fc-close" onClick={onClose} aria-label="关闭">×</button>
        </header>

        <div className="fc-list" ref={listRef}>
          {messages.length === 0 && (
            <p className="fc-empty">
              试试问：“用生活例子解释什么是收敛。”
            </p>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`fc-row ${m.role}`}>
              <div className="fc-bubble">{m.text}</div>
              {m.role === "assistant" && (
                <span className={`fc-tag ${m.source}`}>
                  {m.source === "llm" ? m.model : "规则引擎"}
                </span>
              )}
            </div>
          ))}
          {sending && (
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
            placeholder="输入问题，回车发送"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={sending}
          />
          <button onClick={() => send()} disabled={sending || !input.trim()}>
            {sending ? "发送中" : "发送"}
          </button>
        </div>
      </div>
    </div>
  );
}
