import type { BrandConfigItem, ConversationDetail, DashboardMetrics, NdrListItem } from "./types";

const BASE = import.meta.env.VITE_API_BASE_URL || "";

export class UnauthorizedError extends Error {
  constructor(message = "Authentication required") {
    super(message);
    this.name = "UnauthorizedError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      detail = parsed.detail || errText;
    } catch {
      // ignore
    }
    if (res.status === 401) {
      throw new UnauthorizedError(detail || "Authentication required");
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export const api = {
  health: () => request<{ status: string; tms_configured: boolean; llm_mode: string }>("/health"),
  me: () => request<{ authenticated: boolean; operator_name: string; role: string; email: string }>("/api/auth/me"),
  login: (email: string, password: string) =>
    request<{ authenticated: boolean; operator_name: string; role: string; email: string }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  logout: () => request<{ authenticated: boolean }>("/api/auth/logout", { method: "POST" }),
  metrics: () => request<DashboardMetrics>("/api/metrics"),
  listNdrs: (params: Record<string, string>) => {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== ""));
    return request<{ total: number; items: NdrListItem[] }>(`/api/ndrs?${qs.toString()}`);
  },
  getConversation: (id: string) => request<ConversationDetail>(`/api/conversations/${id}`),
  startConversation: (awb: string) =>
    request<{ conversation_id: string }>(`/api/conversations/start/${awb}`, { method: "POST" }),
  sendCustomerReply: (id: string, text: string) =>
    request<{ messages: Array<{ id: string; text: string }> }>(`/api/conversations/${id}/customer-reply`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  takeover: (id: string, operator_name: string) =>
    request(`/api/conversations/${id}/takeover`, {
      method: "POST",
      body: JSON.stringify({ operator_name }),
    }),
  sendOperatorMessage: (id: string, operator_name: string, text: string) =>
    request(`/api/conversations/${id}/operator-message`, {
      method: "POST",
      body: JSON.stringify({ operator_name, text }),
    }),
  resumeAgent: (id: string, operator_name: string) =>
    request(`/api/conversations/${id}/resume`, {
      method: "POST",
      body: JSON.stringify({ operator_name }),
    }),
  triggerReminder: (id: string, escalate = false) =>
    request<{ sent_count: number }>(`/api/conversations/${id}/reminder?escalate=${escalate}`, {
      method: "POST",
    }),
  triggerVoiceFallback: (id: string) =>
    request<{ status: string; language: string; script: string }>(`/api/conversations/${id}/voice-fallback`, {
      method: "POST",
    }),
  provisionSandbox: () =>
    request<{ tenant_id: string; tms_connected: boolean; ingested: number }>("/api/tms/provision-sandbox", {
      method: "POST",
    }),
  syncTms: () =>
    request<{ fetched: number; ingested_new: number; conversations_started: number; pages_fetched: number; reached_end: boolean }>("/api/tms/sync", {
      method: "POST",
      body: JSON.stringify({ max_pages: null, start_conversations: true }),
    }),
  createSandboxNdr: (reason_code: string, language: string, customer_name: string) =>
    request<{ awb: string; ndr_id: string; conversation_id: string }>("/api/tms/sandbox-ndr", {
      method: "POST",
      body: JSON.stringify({ reason_code, language, customer_name }),
    }),
  checkPincode: (pincode: string) =>
    request<{ pincode: string; valid: boolean; serviceable: boolean }>(`/api/pincodes/${pincode}`),
  listBrands: () => request<BrandConfigItem[]>("/api/brands"),
  updateBrand: (brand: string, payload: Omit<BrandConfigItem, "brand" | "updated_at">) =>
    request(`/api/brands/${encodeURIComponent(brand)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  evalSummary: () => request<Record<string, unknown>>("/api/evaluation/summary"),
  recentWrites: () => request<Array<Record<string, unknown>>>("/api/audit/writes"),
};
