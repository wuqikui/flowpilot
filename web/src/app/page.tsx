"use client";

import { useCallback, useEffect, useState } from "react";

import { getHealthz, getKbStats, listAgentRuns, listApprovals } from "@/lib/api";
import type { AgentRunResult, ApprovalRequest, KbStats } from "@/lib/types";

function StatCard({
  label,
  value,
  hint,
}: {
  label: string;
  value: string | number;
  hint?: string;
}) {
  return (
    <div className="bg-white rounded-lg shadow-sm border border-slate-200 p-5">
      <div className="text-sm text-slate-500">{label}</div>
      <div className="text-3xl font-semibold mt-1 text-slate-900">{value}</div>
      {hint && <div className="text-xs text-slate-400 mt-1">{hint}</div>}
    </div>
  );
}

export default function DashboardPage() {
  const [backend, setBackend] = useState<"ok" | "down" | "checking">("checking");
  const [kb, setKb] = useState<KbStats | null>(null);
  const [runs, setRuns] = useState<AgentRunResult[]>([]);
  const [pending, setPending] = useState<ApprovalRequest[]>([]);

  const refresh = useCallback(async () => {
    try {
      await getHealthz();
      setBackend("ok");
    } catch {
      setBackend("down");
      return;
    }
    const [stats, recentRuns, pendingApprovals] = await Promise.all([
      getKbStats().catch(() => null),
      listAgentRuns(30).catch(() => []),
      listApprovals("pending").catch(() => []),
    ]);
    setKb(stats);
    setRuns(recentRuns);
    setPending(pendingApprovals);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const succeeded = runs.filter((r) => r.status === "succeeded").length;
  const avgLatency = runs.length
    ? Math.round(runs.reduce((sum, r) => sum + r.duration_ms, 0) / runs.length)
    : 0;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">平台总览</h1>
          <p className="text-sm text-slate-500 mt-1">
            一句话 → 意图识别 → Agent 拆解 → RAG / Text2SQL / 采购 → HITL 审批 → ERP
          </p>
        </div>
        <button
          onClick={() => void refresh()}
          className="px-3 py-1.5 text-sm rounded-md bg-slate-900 text-white hover:bg-slate-700"
        >
          刷新
        </button>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          label="后端服务"
          value={backend === "ok" ? "在线" : backend === "checking" ? "…" : "离线"}
          hint={backend === "ok" ? "FastAPI /healthz 200" : "请启动 uvicorn :8000"}
        />
        <StatCard label="知识库" value={kb ? kb.documents : "—"} hint={`共 ${kb?.chunks ?? "—"} 个分块`} />
        <StatCard
          label="Agent 运行（近 30）"
          value={runs.length}
          hint={`成功 ${succeeded} · 平均 ${avgLatency}ms`}
        />
        <StatCard
          label="待人工审批"
          value={pending.length}
          hint={pending.length ? "有超预算采购等待决策" : "暂无挂起的审批"}
        />
      </div>

      <div className="bg-white rounded-lg shadow-sm border border-slate-200">
        <div className="px-5 py-4 border-b border-slate-200 font-medium">
          最近运行
        </div>
        {runs.length === 0 ? (
          <div className="px-5 py-8 text-sm text-slate-400">
            暂无运行记录，去「对话演示」提交一个采购申请试试。
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-slate-500 border-b border-slate-200">
              <tr>
                <th className="px-5 py-2.5 font-medium">线程</th>
                <th className="px-5 py-2.5 font-medium">意图</th>
                <th className="px-5 py-2.5 font-medium">结论</th>
                <th className="px-5 py-2.5 font-medium">状态</th>
                <th className="px-5 py-2.5 font-medium">耗时</th>
              </tr>
            </thead>
            <tbody>
              {runs.slice(0, 8).map((r) => (
                <tr key={r.thread_id} className="border-b border-slate-100">
                  <td className="px-5 py-2.5 font-mono text-xs">{r.thread_id}</td>
                  <td className="px-5 py-2.5">{r.intent?.intent ?? "—"}</td>
                  <td className="px-5 py-2.5">{r.review?.verdict ?? "—"}</td>
                  <td className="px-5 py-2.5">
                    <span
                      className={`px-2 py-0.5 rounded-full text-xs ${
                        r.status === "succeeded"
                          ? "bg-emerald-100 text-emerald-700"
                          : r.status === "failed"
                            ? "bg-rose-100 text-rose-700"
                            : "bg-amber-100 text-amber-700"
                      }`}
                    >
                      {r.status}
                    </span>
                  </td>
                  <td className="px-5 py-2.5 text-slate-500">{r.duration_ms}ms</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
