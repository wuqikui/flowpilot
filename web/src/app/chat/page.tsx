"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  createChatSession,
  getChatHistory,
  listChatSessions,
  postChatMessage,
} from "@/lib/api";
import type { ChatMessage, ChatSession, ChatTurn } from "@/lib/types";

const DEMO_QUERIES = [
  "采购金额超过5万元需要谁审批",
  "年假有多少天",
  "打印机卡纸怎么办",
  "量子计算纠错码的实现原理", // 拒答演示
];

export default function ChatPage() {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loadedId, setLoadedId] = useState<number | null>(null);
  const [sending, setSending] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  const refreshSessions = useCallback(async () => {
    const list = await listChatSessions("console").catch(() => []);
    setSessions(list);
    if (list.length) setActiveId((id) => id ?? list[0].session_id);
  }, []);

  useEffect(() => {
    void refreshSessions();
  }, [refreshSessions]);

  useEffect(() => {
    if (activeId === null) return;
    let current = true;
    setLoadedId(null);
    setMessages([]);
    void getChatHistory(activeId, "console")
      .then((history) => { if (current) setMessages(history); })
      .catch(() => { if (current) setMessages([]); })
      .finally(() => { if (current) setLoadedId(activeId); });
    return () => { current = false; };
  }, [activeId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  async function newSession() {
    const created = await createChatSession({ user_id: "console" });
    setActiveId(created.session_id);
    setMessages([]);
    await refreshSessions();
  }

  async function send(query: string) {
    if (!query.trim() || activeId === null || activeId !== loadedId || sending) return;
    setSending(true);
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: query }]);
    try {
      const turn: ChatTurn = await postChatMessage({
        session_id: activeId,
        query,
        user_id: "console",
      });
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: turn.answer,
          payload: {
            intent: turn.intent,
            citations: turn.citations,
            cache_hit: turn.cache_hit,
            refused: turn.refused,
            latency_ms: turn.latency_ms,
          },
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `调用失败：${(err as Error).message}` },
      ]);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">对话演示</h1>
          <p className="text-sm text-slate-500 mt-1">
            改写 → 意图 → 语义缓存 → 混合检索 → 引用式回答（无 LLM 生成）
          </p>
        </div>
        <div className="flex items-center gap-2">
          {sessions.length > 0 && (
            <select
              disabled={sending}
              value={activeId ?? ""}
              onChange={(e) => setActiveId(Number(e.target.value))}
              className="text-sm px-2.5 py-1.5 rounded-md border border-slate-300 bg-white"
            >
              {sessions.map((s) => (
                <option key={s.session_id} value={s.session_id}>
                  会话 {s.session_id}
                  {s.title ? ` · ${s.title}` : ""}
                </option>
              ))}
            </select>
          )}
          <button
            disabled={sending}
            onClick={() => void newSession()}
            className="px-3 py-1.5 text-sm rounded-md bg-slate-900 text-white hover:bg-slate-700"
          >
            新建会话
          </button>
        </div>
      </div>

      <div className="flex gap-2 flex-wrap">
        {DEMO_QUERIES.map((q) => (
          <button
            key={q}
            onClick={() => void send(q)}
            disabled={activeId === null || activeId !== loadedId || sending}
            className="px-3 py-1.5 text-xs rounded-full border border-slate-300 text-slate-600 hover:bg-slate-200 disabled:opacity-40"
          >
            {q}
          </button>
        ))}
      </div>

      <div className="bg-white rounded-lg shadow-sm border border-slate-200 flex flex-col h-[480px]">
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {activeId === null ? (
            <div className="text-sm text-slate-400 py-10 text-center">
              先「新建会话」，或从左侧最近会话继续。
            </div>
          ) : messages.length === 0 ? (
            <div className="text-sm text-slate-400 py-10 text-center">
              会话 {activeId} 已就绪，点上方示例问题开始。
            </div>
          ) : (
            messages.map((m, i) => (
              <div
                key={i}
                className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[80%] rounded-lg px-4 py-2.5 text-sm whitespace-pre-wrap ${
                    m.role === "user"
                      ? "bg-sky-600 text-white"
                      : "bg-slate-100 text-slate-800"
                  }`}
                >
                  {m.content}
                  {m.payload?.citations && m.payload.citations.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-slate-300/60 text-xs text-slate-500 space-y-0.5">
                      {m.payload.citations.map((c, j) => (
                        <div key={j}>📎 {c}</div>
                      ))}
                    </div>
                  )}
                  {m.role === "assistant" && m.payload?.latency_ms !== undefined && (
                    <div className="mt-1 text-[10px] text-slate-400">
                      意图 {m.payload.intent?.intent} · 缓存{" "}
                      {m.payload.cache_hit ? "命中" : "未中"} ·{" "}
                      {m.payload.latency_ms}ms
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
          <div ref={bottomRef} />
        </div>
        <form
          className="border-t border-slate-200 p-3 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void send(input);
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={activeId === null ? "请先新建会话" : "输入问题，回车发送…"}
            disabled={activeId === null || activeId !== loadedId || sending}
            className="flex-1 text-sm px-3 py-2 rounded-md border border-slate-300 focus:outline-none focus:ring-2 focus:ring-sky-500 disabled:bg-slate-50"
          />
          <button
            type="submit"
            disabled={activeId === null || activeId !== loadedId || sending || !input.trim()}
            className="px-4 py-2 text-sm rounded-md bg-sky-600 text-white hover:bg-sky-500 disabled:opacity-40"
          >
            {sending ? "…" : "发送"}
          </button>
        </form>
      </div>
    </div>
  );
}
