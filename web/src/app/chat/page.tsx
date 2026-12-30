// 会话切换时清除附件和草稿，忽略旧请求返回的历史。听写只填充输入框，发送仍需用户确认。
"use client";

import { MemoryPanel } from "@/components/MemoryPanel";
import { AnswerExport } from "@/components/AnswerExport";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  toggleMemory,
  createChatSession,
  getChatHistory,
  listChatSessions,
  postChatMessage,
  postMedia,
} from "@/lib/api";
import type { ChatMessage, ChatSession, ChatTurn } from "@/lib/types";

import { Dictation, ReadAloud } from "@/components/Voice";
import { extractFrames } from "@/lib/media";

const DEMO_QUERIES = [
  "采购金额超过5万元需要谁审批",
  "年假有多少天",
  "打印机卡纸怎么办",
  "量子计算纠错码的实现原理", // 拒答演示
];

export default function ChatPage() {
  const [personal, setPersonal] = useState(false);
  useEffect(() => setPersonal(!!sessionStorage.getItem("memoryEnabled")), []);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loadedId, setLoadedId] = useState<number | null>(null);
  const [sending, setSending] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [mode, setMode] = useState<"ocr" | "vision">("ocr");
  const busy = activeId === null || activeId !== loadedId || sending;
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
    setFile(null);
    setMode("ocr");
    setInput("");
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

  // 本地识别只提取文字，用户可保留草稿继续问答。视觉模式才发送问题和采样帧。
  async function sendAttachment() {
    if (!file || activeId === null || busy) return;
    if (mode === "vision" && !window.confirm("问题和采样画面将发送到配置的视觉模型，可能产生费用。继续？")) return;
    const query = mode === "ocr" ? "提取画面文字" : input.trim() || "请描述画面中的关键信息";
    setSending(true);
    try {
      const frames = await extractFrames(file);
      const result = await postMedia(activeId, frames, query, mode);
      setMessages(prev => [...prev,
        { role: "user", content: "[附件 · " + frames.length + " 帧] " + query },
        { role: "assistant", content: result.answer },
      ]);
      if (mode === "vision") setInput("");
      setFile(null);
      setMode("ocr");
    } catch (err) {
      window.alert((err as Error).message);
    } finally {
      setSending(false);
    }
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
      {personal && <MemoryPanel />}
      {personal && <p className="text-sm text-slate-600">
        个人记忆已开启。新建会话后试试“记住：我偏好简洁回答”或“回忆：偏好”。记忆指令及答复不保留在聊天记录中。
      </p>}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">对话演示</h1>
          <p className="text-sm text-slate-500 mt-1">
            知识库问答 · 图片与短视频识别 · 普通话听写与朗读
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
          <button disabled={sending} onClick={toggleMemory} className="text-sm underline">
            {personal ? "关闭个人记忆" : "开启个人记忆"}
          </button>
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
            disabled={busy || !!file}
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
                  {m.role === "assistant" && <AnswerExport text={m.content} />}
                  {m.role === "assistant" && <ReadAloud text={m.content} />}
                  {m.role === "assistant" && m.content.startsWith("本地文字识别结果") && (
                    <button className="mt-2 text-xs text-sky-700" disabled={busy || !!file}
                      onClick={() => setInput(old =>
                        (old + m.content.split("\n").slice(1).join(" ")).slice(0, 2000)
                      )}>
                      填入提问框（最多 2000 字）
                    </button>
                  )}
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
        <div className="flex flex-wrap gap-3 px-3 py-2 items-center text-xs text-sky-700">
          <label className="cursor-pointer focus-within:underline">
            添加图片 / 视频
            <input className="sr-only" type="file" disabled={busy}
              accept="image/jpeg,image/png,image/webp,video/mp4,video/webm"
              onChange={e => {
                setFile(e.target.files?.[0] ?? null);
                e.target.value = "";
              }} />
          </label>
          <Dictation key={activeId} disabled={busy || (!!file && mode === "ocr")}
            append={text => setInput(old => (old + text).slice(0, 2000))} />
          {file ? <>
            <span className="max-w-40 truncate">{file.name}</span>
            <select aria-label="附件处理方式" disabled={sending} value={mode}
              onChange={e => setMode(e.target.value === "vision" ? "vision" : "ocr")}>
              <option value="ocr">本地提取文字</option>
              <option value="vision">视觉问答（需配置）</option>
            </select>
            <button disabled={sending} onClick={() => setFile(null)}>移除附件</button>
          </> : <span className="text-slate-500">≤ 50 MiB · 视频 ≤ 2 分钟，仅采样画面</span>}
        </div>
        <form
          className="border-t border-slate-200 p-3 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (file) void sendAttachment();
            else void send(input);
          }}
        >
          <input
            maxLength={2000}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={file && mode === "ocr" ? "仅提取文字，提问请切换到视觉问答" : activeId === null ? "请先新建会话" : "输入问题，回车发送…"}
            disabled={busy || (!!file && mode === "ocr")}
            className="min-w-0 flex-1 text-sm px-3 py-2 rounded-md border border-slate-300 focus:outline-none focus:ring-2 focus:ring-sky-500 disabled:bg-slate-50"
          />
          <button
            type="submit"
            disabled={busy || (!file && !input.trim())}
            className="px-4 py-2 text-sm rounded-md bg-sky-600 text-white hover:bg-sky-500 disabled:opacity-40"
          >
            {sending ? "处理中…" : file && mode === "ocr" ? "识别文字" : "发送"}
          </button>
        </form>
      </div>
    </div>
  );
}
