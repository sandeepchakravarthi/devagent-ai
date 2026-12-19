import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { TaskSummary } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Card, Empty, ErrorBanner, StatusBadge, formatCost, formatTokens, timeAgo } from "../components/ui";

const FILTERS = [
  { value: "", label: "All" },
  { value: "awaiting_plan_approval", label: "Plan approval" },
  { value: "awaiting_pr_approval", label: "PR approval" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
];

export function TasksPage() {
  const { can } = useAuth();
  const [tasks, setTasks] = useState<TaskSummary[] | null>(null);
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .listTasks({ status: status || undefined, mine })
      .then((rows) => {
        setTasks(rows);
        setError(null);
      })
      .catch((err: Error) => setError(err.message));
  }, [status, mine]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [load]);

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Tasks</h1>
          <p className="muted">Every request the agents are working on, with live status.</p>
        </div>
        {can("task:create") && (
          <Link className="btn btn-primary" to="/tasks/new">
            New task
          </Link>
        )}
      </header>
      <ErrorBanner message={error} />
      <Card
        title={
          <div className="filters">
            {FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`chip ${status === f.value ? "chip-active" : ""}`}
                onClick={() => setStatus(f.value)}
              >
                {f.label}
              </button>
            ))}
          </div>
        }
        actions={
          <label className="checkbox">
            <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine
          </label>
        }
      >
        {tasks === null ? (
          <Empty>Loading…</Empty>
        ) : tasks.length === 0 ? (
          <Empty>No tasks yet. Create one to get the agents working.</Empty>
        ) : (
          <table className="table table-hover">
            <thead>
              <tr>
                <th>Task</th>
                <th>Status</th>
                <th>Created by</th>
                <th>Tokens</th>
                <th>Cost</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id}>
                  <td>
                    <Link to={`/tasks/${t.id}`}>{t.title}</Link>
                    {t.pr_url && (
                      <a className="pr-link" href={t.pr_url} target="_blank" rel="noreferrer">
                        PR
                      </a>
                    )}
                  </td>
                  <td>
                    <StatusBadge status={t.status} />
                  </td>
                  <td className="muted">{t.created_by_email}</td>
                  <td>{formatTokens(t.prompt_tokens + t.completion_tokens)}</td>
                  <td>{formatCost(t.cost_usd)}</td>
                  <td className="muted">{timeAgo(t.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
