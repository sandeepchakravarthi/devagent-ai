export type TaskStatus =
  | "queued"
  | "planning"
  | "awaiting_plan_approval"
  | "developing"
  | "testing"
  | "debugging"
  | "reviewing"
  | "awaiting_pr_approval"
  | "creating_pr"
  | "completed"
  | "failed"
  | "rejected"
  | "cancelled";

export const TERMINAL_STATUSES: TaskStatus[] = ["completed", "failed", "rejected", "cancelled"];

export interface User {
  id: number;
  email: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface Session {
  access_token: string;
  expires_in: number;
  user: User;
  permissions: string[];
}

export interface ModelSelection {
  default_model?: string | null;
  agents?: Record<string, string>;
}

export interface TaskSummary {
  id: string;
  title: string;
  status: TaskStatus;
  pending_approval: "plan" | "pr" | null;
  created_by: number;
  created_by_email: string | null;
  pr_url: string | null;
  debug_attempts: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  created_at: string;
  updated_at: string;
}

export interface PlannedFile {
  path: string;
  purpose: string;
}

export interface Plan {
  summary: string;
  requirements: string[];
  files: PlannedFile[];
  steps: string[];
  test_strategy: string;
  dependencies: string[];
  risks: string[];
}

export interface TestFailure {
  test: string;
  message: string;
  details: string;
}

export interface TestReport {
  passed: boolean;
  exit_code: number;
  total: number;
  passed_count: number;
  failed_count: number;
  error_count: number;
  skipped_count: number;
  coverage_percent: number | null;
  duration_seconds: number;
  timed_out: boolean;
  failures: TestFailure[];
  output: string;
  notes: string[];
}

export type Severity = "info" | "low" | "medium" | "high" | "critical";

export interface ReviewIssue {
  severity: Severity;
  message: string;
  file: string | null;
  line: number | null;
  source: string;
}

export interface Review {
  approved: boolean;
  summary: string;
  score: number | null;
  issues: ReviewIssue[];
  blocking_issues: ReviewIssue[];
  tools_run: string[];
}

export interface TaskDetail extends TaskSummary {
  prompt: string;
  model_selection: ModelSelection;
  plan: Plan | null;
  files: Record<string, string> | null;
  test_report: TestReport | null;
  review: Review | null;
  pr_number: number | null;
  branch: string | null;
  error: string | null;
  review_rounds: number;
  completed_at: string | null;
}

export interface TaskEvent {
  id: number;
  agent: string;
  kind: string;
  message: string;
  data: Record<string, unknown> | null;
  created_at: string;
}

export interface LLMCall {
  id: number;
  agent: string;
  model_key: string;
  provider: string;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  latency_ms: number;
  success: boolean;
  error: string | null;
  created_at: string;
}

export interface ModelInfo {
  key: string;
  provider: string;
  model: string;
  display_name: string;
  local: boolean;
  available: boolean;
}

export interface ModelsResponse {
  default_model: string;
  allow_user_override: boolean;
  can_override: boolean;
  models: ModelInfo[];
  agents: Record<string, { model: string; fallback_models: string[] }>;
}

export interface MetricsSummary {
  tasks_total: number;
  tasks_by_status: Record<string, number>;
  success_rate: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  avg_debug_attempts: number;
  per_model: {
    model_key: string;
    calls: number;
    failures: number;
    prompt_tokens: number;
    completion_tokens: number;
    cost_usd: number;
    avg_latency_ms: number;
  }[];
  per_agent: { agent: string; calls: number; tokens: number }[];
}

export type Decision = "approve" | "revise" | "reject";
