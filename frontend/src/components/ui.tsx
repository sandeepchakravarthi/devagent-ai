import type { ReactNode } from "react";
import type { Severity, TaskStatus } from "../api/types";

const STATUS_LABELS: Record<TaskStatus, string> = {
  queued: "Queued",
  planning: "Planning",
  awaiting_plan_approval: "Plan approval",
  developing: "Developing",
  testing: "Testing",
  debugging: "Debugging",
  reviewing: "Reviewing",
  awaiting_pr_approval: "PR approval",
  creating_pr: "Creating PR",
  completed: "Completed",
  failed: "Failed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

function statusTone(status: TaskStatus): string {
  if (status === "completed") return "success";
  if (status === "failed") return "danger";
  if (status === "rejected" || status === "cancelled") return "muted";
  if (status.startsWith("awaiting")) return "warning";
  return "info";
}

export function StatusBadge({ status }: { status: TaskStatus }) {
  const tone = statusTone(status);
  const live = tone === "info";
  return (
    <span className={`badge badge-${tone}`} data-testid="status-badge">
      {live && <span className="pulse" aria-hidden="true" />}
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <span className={`badge sev-${severity}`}>{severity}</span>;
}

export function Card({ title, actions, children }: { title?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-header">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      <div className="card-body">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}

export function ErrorBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div className="alert alert-error" role="alert">
      {message}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(value);
}

export function formatCost(value: number): string {
  if (value === 0) return "$0";
  return value < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

export function timeAgo(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}
