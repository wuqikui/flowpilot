// 管理文档列表和文本录入。增删成功后重新读取统计，避免前端自行推算分块数量。
"use client";

import { useCallback, useEffect, useState } from "react";

import { deleteKbDocument, getKbStats, ingestKbFile, ingestKbText, listKbDocuments } from "@/lib/api";
import type { KbDocument, KbStats } from "@/lib/types";

const DOC_TYPES = [
  { value: "policy", label: "制度 policy" },
  { value: "manual", label: "手册 manual" },
  { value: "faq", label: "FAQ" },
  { value: "table", label: "表格 table" },
];

const SAMPLE = `# 差旅费报销制度

员工出差需提前在 OA 提交差旅申请。

## 报销标准

高铁二等座实报实销，住宿一线城市每晚不超过 400 元。

## 报销时限

出差结束后 10 个工作日内提交报销单据。`;

export default function KbPage() {
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [stats, setStats] = useState<KbStats | null>(null);
  const [title, setTitle] = useState("差旅费报销制度");
  const [docType, setDocType] = useState("policy");
  const [content, setContent] = useState(SAMPLE);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const [list, s] = await Promise.all([
      listKbDocuments().catch(() => []),
      getKbStats().catch(() => null),
    ]);
    setDocs(list);
    setStats(s);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function ingest() {
    setBusy(true);
    setMessage(null);
    try {
      const result = file
        ? await ingestKbFile(file, title, docType)
        : await ingestKbText({ title, doc_type: docType, content });
      const warnings = result.warnings.slice(0, 3).join("，");
      setMessage(
        "入库成功，文档 " + result.document_id + "，切分 " + result.chunk_count + " 块" +
        (warnings ? " · " + warnings : "")
      );
      await refresh();
    } catch (err) {
      setMessage(`入库失败：${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: number) {
    await deleteKbDocument(id).catch(() => undefined);
    await refresh();
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">知识库</h1>
        <p className="text-sm text-slate-500 mt-1">
          解析 → 分块（按 doc_type 定制）→ 嵌入 → PG+pgvector；{stats?.documents ?? "—"} 篇文档 /
          {stats?.chunks ?? "—"} 个分块
        </p>
      </div>

      <div className="grid lg:grid-cols-2 gap-6">
        <div className="bg-white rounded-lg shadow-sm border border-slate-200 p-5 space-y-3">
          <div className="font-medium">文档入库</div>
          <label className="block text-xs text-slate-600">
            PDF、DOCX、Markdown 或 TXT，最大 10 MiB。不选文件时使用下方文本。
            <input type="file" className="block my-2" disabled={busy}
              accept=".pdf,.docx,.md,.markdown,.txt"
              onChange={e => {
                const selected = e.target.files?.[0] ?? null;
                e.target.value = "";
                if (!selected) return;
                if (selected.size > 10 * 1024 ** 2) return setMessage("文件超过 10 MiB");
                setMessage(null);
                setFile(selected);
                setTitle(selected.name);
              }} />
          </label>
          {file && <div className="text-sm break-all">{file.name}
            <button className="ml-2 text-sky-700" disabled={busy}
              onClick={() => { setFile(null); setTitle(""); }}>移除文件</button>
          </div>}
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="文档标题"
            className="w-full text-sm px-3 py-2 rounded-md border border-slate-300 focus:outline-none focus:ring-2 focus:ring-sky-500"
          />
          <select
            value={docType}
            onChange={(e) => setDocType(e.target.value)}
            className="w-full text-sm px-3 py-2 rounded-md border border-slate-300 bg-white"
          >
            {DOC_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
          {!file && <textarea
            value={content}
            onChange={(e) => setContent(e.target.value)}
            rows={12}
            placeholder="粘贴 Markdown 文本…"
            className="w-full text-sm px-3 py-2 rounded-md border border-slate-300 font-mono focus:outline-none focus:ring-2 focus:ring-sky-500"
          />}
          <div className="flex items-center gap-3">
            <button
              onClick={() => void ingest()}
              disabled={busy || !title.trim() || (!file && !content.trim())}
              className="px-4 py-2 text-sm rounded-md bg-sky-600 text-white hover:bg-sky-500 disabled:opacity-40"
            >
              {busy ? "入库中…" : "入库"}
            </button>
            {message && <span className="text-xs text-slate-600">{message}</span>}
          </div>
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-slate-200">
          <div className="px-5 py-4 border-b border-slate-200 font-medium">
            文档列表（{docs.length}）
          </div>
          {docs.length === 0 ? (
            <div className="px-5 py-8 text-sm text-slate-400">知识库为空，先入库一篇文档。</div>
          ) : (
            <ul className="divide-y divide-slate-100">
              {docs.map((d) => (
                <li key={d.id} className="px-5 py-3 flex items-center justify-between">
                  <div>
                    <div className="text-sm font-medium">{d.title}</div>
                    <div className="text-xs text-slate-400 mt-0.5">
                      {d.doc_type} · {d.chunk_count} 块 · {d.source_name}
                    </div>
                  </div>
                  <button
                    onClick={() => void remove(d.id)}
                    className="px-2.5 py-1 text-xs rounded-md border border-rose-200 text-rose-600 hover:bg-rose-50"
                  >
                    删除
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
