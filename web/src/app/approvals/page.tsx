"use client";

import { useCallback, useEffect, useState } from "react";

import { decideApproval, listApprovals } from "@/lib/api";
import type { ApprovalRequest, DecisionResponse } from "@/lib/types";

export default function ApprovalsPage() {
  const [tab, setTab] = useState<"pending" | "approved" | "rejected">("pending");
  const [items, setItems] = useState<ApprovalRequest[]>([]);
  const [decidedBy, setDecidedBy] = useState("总监");
  const [busyThread, setBusyThread] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<DecisionResponse | null>(null);

  const refresh = useCallback(async () => {
    setItems(await listApprovals(tab).catch(() => []));
  }, [tab]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function decide(
    threadId: string,
    decision: "approved" | "rejected",
  ) {
    setBusyThread(threadId);
    setLastResult(null);
    try {
      const result = await decideApproval({
        thread_id: threadId,
        decision,
        decided_by: decidedBy || "reviewer",
      });
      setLastResult(result);
      await refresh();
    } catch (err) {
      const msg = (err as Error).message;
      alert(
        msg.includes("409") || msg.includes("already")
          ? "该审批已被处理（重复决策冲突）"
          : `决策失败：${msg}`,
      );
    } finally {
      setBusyThread(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-bold">审批中心（HITL）</h1>
          <p className="text-sm text-slate-500 mt-1">
            超预算采购挂起等待人工决策：批准 → 直接建单并置为已批准；拒绝 → 不建单
          </p>
        </div>
        <label className="text-sm text-slate-500 flex items-center gap-2">
          决策人
          <input
            value={decidedBy}
            onChange={(e) => setDecidedBy(e.target.value)}
            className="px-3 py-1.5 text-sm rounded-md border border-slate-300 w-36"
          />
        </label>
      </div>

      <div className="flex gap-2">
        {(["pending", "approved", "rejected"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`px-4 py-1.5 text-sm rounded-full ${
              tab === t
                ? "bg-slate-900 text-white"
                : "bg-white border border-slate-300 text-slate-600 hover:bg-slate-100"
            }`}
          >
            {t === "pending" ? "待审批" : t === "approved" ? "已批准" : "已拒绝"}
          </button>
        ))}
      </div>

      {lastResult && (
        <div className="bg-sky-50 border border-sky-200 rounded-lg p-4 text-sm">
          <span className="font-medium">
            决策 {lastResult.decision === "approved" ? "批准" : "拒绝"}成功
          </span>
          {lastResult.order_no && (
            <span className="ml-2">
              订单 <span className="font-mono">{lastResult.order_no}</span>
            </span>
          )}
          <div className="text-xs text-slate-600 mt-1">{lastResult.final_answer}</div>
        </div>
      )}

      <div className="bg-white rounded-lg shadow-sm border border-slate-200">
        {items.length === 0 ? (
          <div className="px-5 py-10 text-sm text-slate-400 text-center">
            没有{tab === "pending" ? "待处理的" : "符合条件"}审批。
            去「Agent 运行」跑一笔超预算采购（5 台服务器·财务部）来触发 HITL。
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {items.map((a) => (
              <li key={a.thread_id} className="px-5 py-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="space-y-1">
                    <div className="text-sm">{a.query}</div>
                    <div className="text-xs text-slate-500">
                      {a.department} · {a.item} × {a.quantity} · 金额{" "}
                      <span className="text-rose-600 font-medium">
                        {a.total_amount.toLocaleString()} 元
                      </span>{" "}
                      · 剩余预算 {a.budget_remaining.toLocaleString()} 元 ·{" "}
                      <span className="font-mono">{a.thread_id}</span>
                    </div>
                    {a.status !== "pending" && a.decided_by && (
                      <div className="text-xs text-emerald-600">
                        {a.decided_by} 于 {a.decided_at ?? ""} 决策
                      </div>
                    )}
                  </div>
                  {a.status === "pending" && (
                    <div className="flex gap-2 shrink-0">
                      <button
                        onClick={() => void decide(a.thread_id, "approved")}
                        disabled={busyThread === a.thread_id}
                        className="px-3 py-1.5 text-xs rounded-md bg-emerald-600 text-white hover:bg-emerald-500 disabled:opacity-40"
                      >
                        批准
                      </button>
                      <button
                        onClick={() => void decide(a.thread_id, "rejected")}
                        disabled={busyThread === a.thread_id}
                        className="px-3 py-1.5 text-xs rounded-md bg-rose-600 text-white hover:bg-rose-500 disabled:opacity-40"
                      >
                        拒绝
                      </button>
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
