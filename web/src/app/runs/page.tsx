// 运行一次任务后展示每一步的耗时和输出。等待审批的任务需要到审批中心继续。
"use client";

import { AnswerExport } from "@/components/AnswerExport";
import { useCallback, useEffect, useState } from "react";

import { ReadAloud } from "@/components/Voice";
import { listAgentRuns, runAgent } from "@/lib/api";
import type { AgentRunResult } from "@/lib/types";

const SAMPLES = [
  "帮我提交一个采购申请，买2台服务器，单价62000元，技术部",
  "帮我提交一个采购申请，买5台服务器，单价62000元，财务部", // 超预算 → HITL
  "统计一下各部门的采购单总数",
];

function StatusBadge({ status }: { status: string }) {
  const style =
    status === "succeeded"
      ? "bg-emerald-100 text-emerald-700"
      : status === "failed"
        ? "bg-rose-100 text-rose-700"
        : "bg-amber-100 text-amber-700";
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs ${style}`}>{status}</span>
  );
}

export default function RunsPage() {
  const [runs, setRuns] = useState<AgentRunResult[]>([]);
  const [selected, setSelected] = useState<AgentRunResult | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    setRuns(await listAgentRuns(30).catch(() => []));
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function launch(query: string) {
    setBusy(true);
    try {
      const result = await runAgent({ query });
      setSelected(result);
      await refresh();
    } catch (err) {
      alert(`运行失败：${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Agent 运行</h1>
        <p className="text-sm text-slate-500 mt-1">
          plan → execute（重试+预算门）→ review，全程审计留痕
        </p>
      </div>

      <div className="flex gap-2 flex-wrap">
        {SAMPLES.map((q) => (
          <button
            key={q}
            onClick={() => void launch(q)}
            disabled={busy}
            className="px-3 py-1.5 text-xs rounded-full border border-slate-300 text-slate-600 hover:bg-slate-200 disabled:opacity-40"
          >
            ▶ {q.slice(0, 24)}…
          </button>
        ))}
      </div>

      <div className="grid lg:grid-cols-2 gap-6">
        <div className="bg-white rounded-lg shadow-sm border border-slate-200">
          <div className="px-5 py-4 border-b border-slate-200 font-medium">
            运行历史（近 30）
          </div>
          {runs.length === 0 ? (
            <div className="px-5 py-8 text-sm text-slate-400">
              暂无记录，点上方示例触发一次运行。
            </div>
          ) : (
            <ul className="divide-y divide-slate-100 max-h-[520px] overflow-y-auto">
              {runs.map((r) => (
                <li key={r.thread_id}>
                  <button
                    onClick={() => setSelected(r)}
                    className={`w-full text-left px-5 py-3 hover:bg-slate-50 ${
                      selected?.thread_id === r.thread_id ? "bg-sky-50" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-sm truncate">{r.query}</span>
                      <StatusBadge status={r.status} />
                    </div>
                    <div className="text-xs text-slate-400 mt-1">
                      {r.thread_id} · {r.intent?.intent} · {r.review?.verdict ?? "—"} ·{" "}
                      {r.duration_ms}ms
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="bg-white rounded-lg shadow-sm border border-slate-200 p-5">
          {!selected ? (
            <div className="text-sm text-slate-400 py-16 text-center">
              选择一条运行查看执行计划与工具轨迹。
            </div>
          ) : (
            <div className="space-y-4 text-sm">
              <div>
                <div className="text-xs text-slate-400 font-medium">问题</div>
                <div className="mt-1">{selected.query}</div>
              </div>
              <div>
                <div className="text-xs text-slate-400 font-medium">
                  最终回答（{selected.status}）
                </div>
                <div className="mt-1 whitespace-pre-wrap bg-slate-50 rounded-md p-3">
                  {selected.final_answer || "（无）"}
                  {selected.final_answer && <AnswerExport text={selected.final_answer} />}
                  {selected.final_answer && <ReadAloud key={selected.thread_id} text={selected.final_answer} />}
                </div>
              </div>
              <div>
                <div className="text-xs text-slate-400 font-medium">执行计划</div>
                <div className="mt-1 space-y-1">
                  {(selected.plan?.steps ?? []).map((s, i) => (
                    <div key={i} className="text-xs text-slate-600">
                      {i + 1}. <span className="font-mono">{s.tool}</span> — {s.purpose}
                    </div>
                  ))}
                </div>
              </div>
              <div>
                <div className="text-xs text-slate-400 font-medium">工具轨迹</div>
                <div className="mt-1 space-y-2">
                  {(selected.trace ?? []).map((t, i) => (
                    <div
                      key={i}
                      className="flex items-start gap-2 text-xs bg-slate-50 rounded-md p-2.5"
                    >
                      <span>{t.ok ? "✅" : "❌"}</span>
                      <div className="flex-1">
                        <span className="font-mono font-medium">{t.tool}</span>
                        <span className="text-slate-400 ml-2">
                          {t.attempts} 次 · {t.duration_ms}ms
                        </span>
                        {t.error && (
                          <div className="text-rose-600 mt-1">{t.error}</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
