import { API_BASE_URL, API_PREFIX } from "../config";
import type {
  Decision,
  LLMCall,
  MetricsSummary,
  ModelSelection,
  ModelsResponse,
  Session,
  TaskDetail,
  TaskEvent,
  TaskSummary,
  User,
} from "./types";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type TokenProvider = () => string | null;
type UnauthorizedHandler = () => void;

let getToken: TokenProvider = () => null;
let onUnauthorized: UnauthorizedHandler = () => undefined;

export function configureClient(tokens: TokenProvider, unauthorized: UnauthorizedHandler): void {
  getToken = tokens;
  onUnauthorized = unauthorized;
}

export function apiUrl(path: string): string {
  return `${API_BASE_URL}${API_PREFIX}${path}`;
}

export function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { msg?: string; loc?: unknown[] }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`)
        .join("; ");
    }
  } catch {
    // body was not JSON
  }
  return `${response.status} ${response.statusText}`;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(apiUrl(path), {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(init.headers as Record<string, string> | undefined),
    },
  });
  if (response.status === 401 && !path.startsWith("/auth/login")) {
    onUnauthorized();
  }
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response));
  }
  return (await response.json()) as T;
}

const json = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const api = {
  login: (email: string, password: string) => request<Session>("/auth/login", json({ email, password })),
  me: () => request<Session>("/auth/me"),

  listTasks: (params: { status?: string; mine?: boolean } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.mine) query.set("mine", "true");
    const suffix = query.toString() ? `?${query}` : "";
    return request<TaskSummary[]>(`/tasks${suffix}`);
  },
  getTask: (id: string) => request<TaskDetail>(`/tasks/${id}`),
  createTask: (prompt: string, title: string | undefined, modelSelection: ModelSelection | undefined) =>
    request<TaskSummary>("/tasks", json({ prompt, title: title || undefined, model_selection: modelSelection })),
  listEvents: (id: string, afterId = 0) => request<TaskEvent[]>(`/tasks/${id}/events?after_id=${afterId}`),
  listLLMCalls: (id: string) => request<LLMCall[]>(`/tasks/${id}/llm-calls`),
  decide: (id: string, stage: "plan" | "pr", decision: Decision, feedback: string) =>
    request<TaskSummary>(`/tasks/${id}/decision`, json({ stage, decision, feedback })),
  cancel: (id: string) => request<TaskSummary>(`/tasks/${id}/cancel`, { method: "POST" }),

  models: () => request<ModelsResponse>("/models"),
  metrics: () => request<MetricsSummary>("/metrics/summary"),

  listUsers: () => request<User[]>("/users"),
  createUser: (email: string, password: string, role: string) =>
    request<User>("/users", json({ email, password, role })),
  updateUser: (id: number, patch: { role?: string; is_active?: boolean }) =>
    request<User>(`/users/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
};

export async function downloadTaskFiles(id: string): Promise<void> {
  const response = await fetch(apiUrl(`/tasks/${id}/download`), { headers: authHeaders() });
  if (!response.ok) throw new ApiError(response.status, await errorMessage(response));
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `devagent-${id.slice(0, 8)}.zip`;
  link.click();
  URL.revokeObjectURL(url);
}
