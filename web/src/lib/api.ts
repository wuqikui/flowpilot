/** FlowPilot API client —— 所有后端调用的唯一出口。 */

import type {
  AgentRunResult,
  ApprovalRequest,
  ChatMessage,
  ChatSession,
  ChatTurn,
  DecisionResponse,
  KbDocument,
  KbStats,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

const PREFIX = `${API_BASE}/api/v1`;

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${PREFIX}${path}`, {
    ...init,
    headers: {
      ...(init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...init?.headers,
    },
    cache: "no-store",
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body.detail) detail = String(body.detail);
    } catch {
      // keep statusText
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

// ---- health ----

export async function getHealthz(): Promise<{ status: string; version: string }> {
  const resp = await fetch(`${API_BASE}/healthz`, { cache: "no-store" });
  return (await resp.json()) as { status: string; version: string };
}

// ---- knowledge base ----

export const getKbStats = () => request<KbStats>("/kb/stats");
export const listKbDocuments = () => request<KbDocument[]>("/kb/documents");

export function ingestKbText(body: {
  title: string;
  doc_type: string;
  content: string;
  filename?: string;
}) {
  const form = new FormData();
  form.set("title", body.title);
  form.set("doc_type", body.doc_type);
  form.set("content", body.content);
  form.set("filename", body.filename ?? "inline.md");
  return request<{ document_id: number; chunk_count: number; warnings: string[] }>(
    "/kb/documents/text",
    { method: "POST", body: form },
  );
}

export const deleteKbDocument = (id: number) =>
  request<{ deleted: number }>(`/kb/documents/${id}`, { method: "DELETE" });

// ---- chat ----

export const createChatSession = (body: { user_id: string; title?: string }) =>
  request<ChatSession>("/chat/sessions", { method: "POST", body: JSON.stringify(body) });

export const listChatSessions = (userId?: string) =>
  request<ChatSession[]>(`/chat/sessions${userId ? `?user_id=${encodeURIComponent(userId)}` : ""}`);

export const getChatHistory = (sessionId: number, userId = "anonymous") =>
  request<ChatMessage[]>(`/chat/sessions/${sessionId}/history?user_id=${encodeURIComponent(userId)}`);

export function postChatMessage(body: {
  session_id: number;
  query: string;
  user_id?: string;
}) {
  return request<ChatTurn>("/chat/messages", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

// ---- agent ----

export function runAgent(body: { query: string; thread_id?: string }) {
  return request<AgentRunResult>("/agent/run", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export const listAgentRuns = (limit = 30) =>
  request<AgentRunResult[]>(`/agent/runs?limit=${limit}`);

// ---- approvals ----

export const listApprovals = (status?: "pending" | "approved" | "rejected") =>
  request<ApprovalRequest[]>(
    `/agent/approvals${status ? `?status=${status}` : ""}`,
  );

export function decideApproval(body: {
  thread_id: string;
  decision: "approved" | "rejected";
  decided_by: string;
}) {
  return request<DecisionResponse>(
    `/agent/approvals/${body.thread_id}/decision`,
    {
      method: "POST",
      body: JSON.stringify({
        decision: body.decision,
        decided_by: body.decided_by,
      }),
    },
  );
}
