"use client";

import { useState } from "react";
import { forgetMemory, listMemories, type MemoryItem } from "@/lib/api";

export function MemoryPanel() {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");

  // 按末条编号翻页，删除后重新读取，避免偏移量变化导致漏项。
  async function load(before?: number, remove?: number) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (remove !== undefined) {
        await forgetMemory(remove);
        setItems([]);
      }
      const rows = await listMemories(before);
      setItems(prev => before ? [...prev, ...rows] : rows);
      setMore(rows.length === 20);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="rounded-lg border p-3 text-sm"
      onToggle={event => { if (event.currentTarget.open) void load(); }}>
      <summary className="cursor-pointer font-medium">管理个人记忆</summary>
      <p className="my-2 text-slate-600">新经历保留 90 天。删除后无法恢复，已显示的聊天内容不会随之清除。</p>
      <button disabled={busy} className="underline" onClick={() => void load()}>刷新</button>
      {busy && <span role="status"> 正在处理…</span>}
      {error && <p role="alert">{error}</p>}
      {!busy && !error && !items.length && <p>暂无个人记忆</p>}
      <ul>
        {items.map(item => (
          <li key={item.id} className="flex items-center justify-between gap-3 border-t py-2">
            <div className="min-w-0 break-words">
              <small>{item.category} · 会话 {item.source} · {item.expires
                ? new Date(item.expires).toLocaleString() + " 到期" : "长期保留"}</small>
              <p>{item.content}</p>
              {!!item.revisions?.length && <details>
                <summary className="cursor-pointer">查看历史版本</summary>
                {item.revisions.map((r, i) => <p key={i}>
                  {new Date(r.changed).toLocaleString()} · 会话 {r.session} · {r.content}
                </p>)}
              </details>}
            </div>
            <button disabled={busy} className="shrink-0 text-red-700" onClick={() => {
              if (window.confirm("永久删除这条记忆？\n" + item.content)) void load(undefined, item.id);
            }}>删除</button>
          </li>
        ))}
      </ul>
      {more && items.length > 0 && <button disabled={busy} className="underline"
        onClick={() => void load(items[items.length - 1].id)}>加载更多</button>}
    </details>
  );
}
