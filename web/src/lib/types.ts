/** FlowPilot API 类型定义（与 FastAPI 响应 schema 对齐）。 */

export type RunStatus = "pending" | "running" | "succeeded" | "failed" | "needs_human";

export interface StepResult {
  tool: string;
  ok: boolean;
  data: Record<string, unknown>;
  error?: string | null;
  attempts: number;
  purpose?: string;
  duration_ms?: number;
}

export interface AgentRunResult {
  thread_id: string;
  query: string;
  intent: { intent?: string; confidence?: number; matched?: Record<string, string[]> };
  plan: { intent?: string; rationale?: string; steps?: { tool: string; purpose?: string }[] };
  trace: StepResult[];
  review: {
    verdict?: string;
    total_amount?: number;
    budget_remaining?: number;
    failed_steps?: string[];
  };
  status: RunStatus;
  final_answer: string;
  duration_ms: number;
}

export interface KbDocument {
  id: number;
  title: string;
  doc_type: string;
  source_name: string;
  chunk_count: number;
  created_at: string | null;
}

export interface KbStats {
  documents: number;
  chunks: number;
}

export interface ChatSession {
  session_id: number;
  user_id: string;
  title: string | null;
  created_at?: string;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  payload?: {
    intent?: { intent?: string; confidence?: number };
    citations?: string[];
    cache_hit?: boolean;
    refused?: boolean;
    latency_ms?: number;
  };
}

export interface ChatTurn {
  answer: string;
  intent: { intent?: string; confidence?: number };
  citations?: string[];
  cache_hit: boolean;
  refused: boolean;
  latency_ms: number;
  session_id: number;
}

export interface ApprovalRequest {
  thread_id: string;
  query: string;
  item: string;
  quantity: number;
  unit_price: number;
  total_amount: number;
  budget_remaining: number;
  department: string;
  status: "pending" | "approved" | "rejected";
  decided_by: string | null;
  decided_at: string | null;
  created_at: string | null;
}

export interface DecisionResponse {
  thread_id: string;
  decision: string;
  status: string;
  final_answer: string;
  order_no: string | null;
}
