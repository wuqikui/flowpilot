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

// 当前标签页独立开关。同一浏览器下次开启仍使用原凭证。
export function toggleMemory() {
  if (sessionStorage.getItem("memoryEnabled")) {
    sessionStorage.removeItem("memoryEnabled");
  } else {
    if (!window.confirm("仅在个人设备开启。若管理员启用了记忆模型，保存时会向模型发送自述和最多五条相关记忆。同一浏览器的其他使用者也能读取记忆。关闭或删除会话不会删除记忆。请勿保存敏感信息。")) return;
    if (!localStorage.getItem("flowpilotMemory")) {
      const bytes = crypto.getRandomValues(new Uint8Array(32));
      localStorage.setItem("flowpilotMemory", Array.from(bytes, b => b.toString(16).padStart(2, "0")).join(""));
    }
    sessionStorage.setItem("memoryEnabled", "1");
  }
  window.location.reload();
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const personal = path.startsWith("/chat/") && typeof window !== "undefined" && sessionStorage.getItem("memoryEnabled");
  const token = personal ? localStorage.getItem("flowpilotMemory") : null;
  if (personal && !token) throw new Error("记忆凭证丢失，请关闭个人记忆后重新开启");
  // 上传表单由浏览器补齐边界，普通请求则使用 JSON。读取业务数据时绕过页面缓存。
  const resp = await fetch(`${PREFIX}${path}`, {
    ...init,
    headers: {
      ...(init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...init?.headers,
      ...(token ? { "X-FlowPilot-Memory": token } : {}),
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

// 文件和手动录入共用后端的去重、分块和缓存失效逻辑。
export function ingestKbFile(file: File, title: string, type: string) {
  const form = new FormData();
  form.set("file", file);
  form.set("title", title);
  form.set("doc_type", type);
  return request<{ document_id: number; chunk_count: number; warnings: string[] }>(
    "/kb/documents/file", { method: "POST", body: form },
  );
}

// TXT 在本地生成，Word 由服务端转换。完成后释放临时下载地址。
export async function downloadAnswer(text: string, format: "docx" | "txt") {
  let blob: Blob;
  if (format === "txt") {
    blob = new Blob(["\uFEFF", text], { type: "text/plain;charset=utf-8" });
  } else {
    const res = await fetch(PREFIX + "/chat/export/docx", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!res.ok) throw Error("Word 导出失败，请检查后端或改用 TXT");
    blob = await res.blob();
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "FlowPilot." + format;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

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

// 只上传抽取并重编码的画面。浏览器负责生成 multipart 边界。
export function postMedia(id: number, frames: Blob[], query: string, mode: "ocr" | "vision") {
  const data = new FormData();
  data.set("session_id", String(id));
  data.set("user_id", "console");
  data.set("query", query);
  data.set("mode", mode);
  frames.forEach((frame, i) => data.append("frames", frame, i + ".jpg"));
  return request<{ answer: string }>("/chat/media", { method: "POST", body: data });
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


export type MemoryItem = {
  revisions: { content: string; session: number; changed: string }[];
  id: number;
  category: string;
  content: string;
  source: number;
  expires: string | null;
};

export const listMemories = (before?: number) =>
  request<MemoryItem[]>("/chat/memories" + (before ? "?before=" + before : ""));

export const forgetMemory = (id: number) =>
  request<{ deleted: number }>("/chat/memories/" + id, { method: "DELETE" });
