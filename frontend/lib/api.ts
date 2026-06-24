export type Session = {
  id: string;
  original_question: string;
  motion: string | null;
  status: string;
  agent_count: number;
  planned_rounds: number;
  current_round: number;
  budget_cents: number;
  spent_cents: number;
  model_connection_id?: string | null;
  delegate_model_id?: string | null;
  chair_model_id?: string | null;
  preferences: Record<string, unknown>;
  structured_motion: Record<string, unknown>;
  cost_by_stage: CostStage[];
};

export type CostStage = {
  purpose: string;
  label: string;
  call_count: number;
  success_count: number;
  failure_count: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  spent_cents: number;
  reserved_cents: number;
};

export type Agent = {
  id: string;
  name: string;
  camp: "support" | "opposition" | "chair";
  domain: string;
  objective: string;
  bias_to_avoid: string[];
  evidence_standard: string;
  initial_stance: string;
  current_stance: string;
  confidence: number;
  status: string;
  replacement_for_id?: string | null;
  avatar_key: string;
  persona: Record<string, unknown>;
  skill_prompt: string;
};

export type Evidence = {
  id: string;
  source_type: string;
  source_name: string;
  source_url?: string | null;
  evidence_code: string;
  locator: Record<string, unknown>;
  content_hash: string;
  content_summary: string;
  credibility: number;
  injection_risk: boolean;
  excluded: boolean;
};

export type ModelDefinition = {
  id: string;
  provider_model_id: string;
  display_name: string;
  supports_stream: boolean;
  supports_json_schema: boolean;
  supports_json_object: boolean;
  supports_tools: boolean;
  supports_thinking: boolean;
  supports_temperature: boolean;
  context_window?: number | null;
  max_output_tokens?: number | null;
  capability_probe_result: Record<string, unknown>;
  capability_checked_at?: string | null;
  is_enabled: boolean;
};

export type ModelConnection = {
  id: string;
  provider_type: ProviderType;
  display_name: string;
  base_url: string;
  key_last_four: string;
  is_temporary: boolean;
  status: string;
  last_tested_at?: string | null;
  last_test_error_code?: string | null;
  default_model_id?: string | null;
  models: ModelDefinition[];
};

export type ModelConnectionTestResult = {
  ok: boolean;
  status: string;
  error_code?: string | null;
  models: string[];
};

export type ProviderType =
  | "openai"
  | "openai_compatible"
  | "deepseek"
  | "qwen_dashscope"
  | "moonshot"
  | "zhipu"
  | "anthropic";

export type Replay = {
  session: Session;
  agents: Agent[];
  evidence: Evidence[];
  rounds: Array<{
    id: string;
    number: number;
    objective: string;
    summary: Record<string, unknown>;
    statements: Array<{
      agent_id: string;
      camp: string;
      public_statement: string;
      structured_output: Record<string, unknown>;
    }>;
  }>;
  votes: Array<Record<string, unknown>>;
  report: { first_paragraph: string; markdown: string; pdf_path?: string | null } | null;
};

export type VoteRecord = {
  agent_id: string;
  vote: "support" | "oppose";
  confidence: number;
  top_reasons: string[];
  largest_uncertainty: string;
  conditions_to_reverse_vote: string[];
  sealed: boolean;
};

export type SessionReview = {
  id: string;
  original_question: string;
  motion: string | null;
  status: string;
  agent_count: number;
  planned_rounds: number;
  current_round: number;
  created_at: string;
  report_id: string;
  report_created_at: string;
  first_paragraph: string;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {})
      },
      cache: "no-store"
    });
  } catch {
    throw new Error("后端 API 暂不可用，请确认服务已启动后重试");
  }
  if (!response.ok) {
    throw new Error(await errorMessage(response));
  }
  return response.json();
}

async function errorMessage(response: Response): Promise<string> {
  const text = await response.text();
  if (!text) return response.statusText;
  if (text.trim() === "Internal Server Error") {
    return "后端处理失败或模型调用异常，请稍后重试；如果持续出现，请查看后端日志";
  }
  try {
    const data = JSON.parse(text) as { detail?: unknown };
    if (typeof data.detail === "string") return data.detail;
    if (data.detail) return JSON.stringify(data.detail);
  } catch {
    return text;
  }
  return text;
}

export const api = {
  sessionReviews: () => request<SessionReview[]>("/api/sessions/reviews"),
  readSession: (id: string) => request<Session>(`/api/sessions/${id}`),
  createSession: (body: {
    original_question: string;
    agent_count: number;
    planned_rounds: number;
    budget_cents: number;
    model_connection_id?: string | null;
    delegate_model_id?: string | null;
    chair_model_id?: string | null;
    preferences: Record<string, unknown>;
  }) =>
    request<Session>("/api/sessions", {
      method: "POST",
      body: JSON.stringify(body)
    }),
  frameMotion: (id: string) => request<Session>(`/api/sessions/${id}/frame-motion`, { method: "POST" }),
  confirmMotion: (id: string, motion: string) =>
    request<Session>(`/api/sessions/${id}/confirm-motion`, {
      method: "POST",
      body: JSON.stringify({ motion, preferences: {} })
    }),
  addEvidence: (id: string, content: string) =>
    request<Evidence>(`/api/sessions/${id}/evidence`, {
      method: "POST",
      body: JSON.stringify({ source_type: "text", source_name: "用户粘贴资料", content })
    }),
  addUrlEvidence: (id: string, sourceName: string, sourceUrl: string, content: string) =>
    request<Evidence>(`/api/sessions/${id}/evidence`, {
      method: "POST",
      body: JSON.stringify({ source_type: "url", source_name: sourceName, source_url: sourceUrl, content })
    }),
  uploadEvidenceFile: async (id: string, file: File) => {
    const form = new FormData();
    form.append("upload", file);
    const response = await fetch(`/api/sessions/${id}/evidence/upload`, {
      method: "POST",
      body: form,
      cache: "no-store"
    });
    if (!response.ok) {
      throw new Error(await errorMessage(response));
    }
    return response.json() as Promise<Evidence>;
  },
  generateRoster: (id: string) => request<Agent[]>(`/api/sessions/${id}/generate-roster`, { method: "POST" }),
  startRound: (id: string) => request(`/api/sessions/${id}/rounds/start`, { method: "POST" }),
  vote: (id: string) => request(`/api/sessions/${id}/vote`, { method: "POST" }),
  votes: (id: string) => request<VoteRecord[]>(`/api/sessions/${id}/votes`),
  report: (id: string) => request<Replay["report"]>(`/api/sessions/${id}/report`),
  addIntervention: (id: string, actionType: string, payload: Record<string, unknown>) =>
    request(`/api/sessions/${id}/interventions`, {
      method: "POST",
      body: JSON.stringify({ action_type: actionType, payload })
    }),
  closeDebate: (id: string) => request<Session>(`/api/sessions/${id}/close-debate`, { method: "POST" }),
  pause: (id: string) => request<Session>(`/api/sessions/${id}/pause`, { method: "POST" }),
  resume: (id: string) => request<Session>(`/api/sessions/${id}/resume`, { method: "POST" }),
  replay: (id: string) => request<Replay>(`/api/sessions/${id}/replay`),
  reportMarkdownUrl: (id: string) => `/api/sessions/${id}/report/markdown`,
  reportPdfUrl: (id: string) => `/api/sessions/${id}/report/pdf`,
  listModelConnections: () => request<ModelConnection[]>("/api/model-connections"),
  testModelConnection: (body: { base_url: string; api_key: string; provider_type?: ProviderType }) =>
    request<ModelConnectionTestResult>("/api/model-connections/test", {
      method: "POST",
      body: JSON.stringify({ provider_type: "openai_compatible", ...body })
    }),
  createModelConnection: (body: {
    display_name: string;
    base_url: string;
    api_key: string;
    is_temporary: boolean;
    default_model_id?: string | null;
    provider_type?: ProviderType;
  }) =>
    request<ModelConnection>("/api/model-connections", {
      method: "POST",
      body: JSON.stringify({ provider_type: "openai_compatible", ...body })
    }),
  refreshModelConnection: (id: string) =>
    request<ModelConnection>(`/api/model-connections/${id}/refresh-models`, { method: "POST" }),
  deleteModelConnection: (id: string) =>
    fetch(`/api/model-connections/${id}`, { method: "DELETE", cache: "no-store" }).then((response) => {
      if (!response.ok) return errorMessage(response).then((message) => { throw new Error(message); });
    })
};
