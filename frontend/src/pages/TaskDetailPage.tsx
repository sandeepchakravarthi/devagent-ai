import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, downloadTaskFiles } from "../api/client";
import { TERMINAL_STATUSES, type Decision, type LLMCall, type TaskDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { FileViewer, PlanView, ReviewView, TestReportView, Timeline, UsageTable } from "../components/TaskPanels";
import { Card, Empty, ErrorBanner, Stat, StatusBadge, formatCost, formatTokens } from "../components/ui";
import { useEventStream } from "../hooks/useEventStream";

type Tab = "overview" | "code" | "tests" | "review" | "timeline" | "usage";

function ApprovalPanel({ task, onDone }: { task: TaskDetail; onDone: () => void }) {
  const stage = task.pending_approval;
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!stage) return null;

  async function decide(decision: Decision) {
    if (!stage) return;
    setBusy(true);
    setError(null);
    try {
      await api.decide(task.id, stage, decision, feedback);
      setFeedback("");
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Decision failed");
    } finally {
      setBusy(false);
    }
  }

  const label = stage === "plan" ? "Approve the plan" : "Approve the pull request";
  return (
    <section className="approval" aria-label="Human approval">
      <h2>{label}</h2>
      <p className="muted">
        {stage === "plan"
          ? "The agents wait for you before writing any code. Approve, ask for changes, or reject."
          : "Tests and the automated review are done. Approve to open the pull request on GitHub."}
      </p>
      <ErrorBanner message={error} />
      <textarea
        rows={3}
        placeholder="Feedback (required when asking for changes)"
        value={feedback}
        onChange={(e) => setFeedback(e.target.value)}
      />
      <div className="form-actions">
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => decide("approve")}>
          Approve
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy || !feedback.trim()}
          onClick={() => decide("revise")}
          title="Send feedback to the agents"
        >
          Request changes
        </button>
        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => decide("reject")}>
          Reject
        </button>
      </div>
    </section>
  );
}

export function TaskDetailPage() {
  const { taskId = "" } = useParams();
  const { can } = useAuth();
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [calls, setCalls] = useState<LLMCall[]>([]);
  const [tab, setTab] = useState<Tab>("overview");
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .getTask(taskId)
      .then((t) => {
        setTask(t);
        setError(null);
      })
      .catch((err: Error) => setError(err.message));
    api
      .listLLMCalls(taskId)
      .then(setCalls)
      .catch(() => undefined);
  }, [taskId]);

  const { events, connected } = useEventStream(taskId, refresh);

  useEffect(() => {
    refresh();
  }, [refresh]);

  if (!task) return <div className="page">{error ? <ErrorBanner message={error} /> : <Empty>Loading…</Empty>}</div>;

  const finished = TERMINAL_STATUSES.includes(task.status);
  const tabs: [Tab, string, boolean][] = [
    ["overview", "Overview", true],
    ["code", `Code${task.files ? ` (${Object.keys(task.files).length})` : ""}`, Boolean(task.files)],
    ["tests", "Tests", Boolean(task.test_report)],
    ["review", "Review", Boolean(task.review)],
    ["timeline", `Timeline (${events.length})`, true],
    ["usage", "Tokens & cost", true],
  ];

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <div className="title-row">
            <h1>{task.title}</h1>
            <StatusBadge status={task.status} />
            {!finished && (
              <span className={`live ${connected ? "on" : ""}`}>{connected ? "live" : "reconnecting…"}</span>
            )}
          </div>
          <p className="muted">
            by {task.created_by_email} · task <code>{task.id.slice(0, 8)}</code>
          </p>
        </div>
        <div className="header-actions">
          {task.pr_url && (
            <a className="btn btn-primary" href={task.pr_url} target="_blank" rel="noreferrer">
              View pull request #{task.pr_number}
            </a>
          )}
          {task.files && (
            <button type="button" className="btn" onClick={() => void downloadTaskFiles(task.id)}>
              Download code
            </button>
          )}
          {!finished && can("task:cancel") && (
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => void api.cancel(task.id).then(refresh, (err: Error) => setError(err.message))}
            >
              Cancel
            </button>
          )}
        </div>
      </header>
      <ErrorBanner message={error} />
      {task.error && <div className="alert alert-error">{task.error}</div>}

      <div className="stats">
        <Stat label="Debug attempts" value={task.debug_attempts} />
        <Stat label="Review rounds" value={task.review_rounds} />
        <Stat label="Tokens" value={formatTokens(task.prompt_tokens + task.completion_tokens)} />
        <Stat label="Cost" value={formatCost(task.cost_usd)} hint="local models cost $0" />
      </div>

      {can("task:approve") && <ApprovalPanel task={task} onDone={refresh} />}

      <nav className="tabs" role="tablist">
        {tabs.map(([id, label, enabled]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            disabled={!enabled}
            className={tab === id ? "active" : ""}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <div className="stack">
          <Card title="Request">
            <p className="prewrap">{task.prompt}</p>
          </Card>
          <Card title="Plan">{task.plan ? <PlanView plan={task.plan} /> : <Empty>The planner is working…</Empty>}</Card>
        </div>
      )}
      {tab === "code" && task.files && (
        <Card title="Generated files">
          <FileViewer files={task.files} />
        </Card>
      )}
      {tab === "tests" && task.test_report && (
        <Card title="Test results (Docker sandbox)">
          <TestReportView report={task.test_report} />
        </Card>
      )}
      {tab === "review" && task.review && (
        <Card title="Quality and security review">
          <ReviewView review={task.review} />
        </Card>
      )}
      {tab === "timeline" && (
        <Card title="Agent timeline">
          <Timeline events={events} />
        </Card>
      )}
      {tab === "usage" && <UsageTable calls={calls} />}
    </div>
  );
}
