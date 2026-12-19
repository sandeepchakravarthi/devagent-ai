import { useMemo, useState } from "react";
import type { LLMCall, Plan, Review, TaskEvent, TestReport } from "../api/types";
import { Card, Empty, SeverityBadge, formatCost, formatTokens } from "./ui";

export function PlanView({ plan }: { plan: Plan }) {
  return (
    <div className="plan">
      <p className="lead">{plan.summary}</p>
      <div className="grid-2">
        <div>
          <h3>Steps</h3>
          <ol>
            {plan.steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </div>
        <div>
          <h3>Files</h3>
          <ul className="file-list">
            {plan.files.map((f) => (
              <li key={f.path}>
                <code>{f.path}</code> <span className="muted">{f.purpose}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
      {plan.test_strategy && (
        <>
          <h3>Test strategy</h3>
          <p>{plan.test_strategy}</p>
        </>
      )}
      {plan.risks.length > 0 && (
        <>
          <h3>Risks</h3>
          <ul>
            {plan.risks.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export function TestReportView({ report }: { report: TestReport }) {
  return (
    <div>
      <div className="stats-row">
        <div className={`pill ${report.passed ? "pill-success" : "pill-danger"}`}>
          {report.passed ? "Passing" : "Failing"}
        </div>
        <span>
          {report.passed_count}/{report.total} passed
        </span>
        <span>{report.failed_count + report.error_count} failed</span>
        <span>coverage {report.coverage_percent == null ? "n/a" : `${report.coverage_percent.toFixed(1)}%`}</span>
        <span>{report.duration_seconds.toFixed(1)}s</span>
        {report.timed_out && <span className="pill pill-danger">timed out</span>}
      </div>
      {report.notes.map((note, i) => (
        <div key={i} className="alert alert-info">
          {note}
        </div>
      ))}
      {report.failures.length > 0 && (
        <ul className="failures">
          {report.failures.map((f, i) => (
            <li key={i}>
              <code>{f.test}</code>
              <pre>{f.message}</pre>
            </li>
          ))}
        </ul>
      )}
      {report.output && (
        <details>
          <summary>pytest output</summary>
          <pre className="console">{report.output}</pre>
        </details>
      )}
    </div>
  );
}

export function ReviewView({ review }: { review: Review }) {
  const [onlyBlocking, setOnlyBlocking] = useState(false);
  const issues = onlyBlocking ? review.blocking_issues : review.issues;
  return (
    <div>
      <div className="stats-row">
        <div className={`pill ${review.approved ? "pill-success" : "pill-warning"}`}>
          {review.approved ? "Approved by reviewer agent" : `${review.blocking_issues.length} blocking issue(s)`}
        </div>
        {review.score != null && <span>score {review.score}/10</span>}
        <span>tools: {review.tools_run.join(", ") || "none"}</span>
      </div>
      <p>{review.summary}</p>
      {review.issues.length > 0 && (
        <>
          <label className="checkbox">
            <input type="checkbox" checked={onlyBlocking} onChange={(e) => setOnlyBlocking(e.target.checked)} />
            Only blocking issues
          </label>
          <table className="table">
            <thead>
              <tr>
                <th>Severity</th>
                <th>Source</th>
                <th>Location</th>
                <th>Finding</th>
              </tr>
            </thead>
            <tbody>
              {issues.map((issue, i) => (
                <tr key={i}>
                  <td>
                    <SeverityBadge severity={issue.severity} />
                  </td>
                  <td>{issue.source}</td>
                  <td>
                    <code>
                      {issue.file ?? "—"}
                      {issue.line ? `:${issue.line}` : ""}
                    </code>
                  </td>
                  <td>{issue.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

export function FileViewer({ files }: { files: Record<string, string> }) {
  const paths = useMemo(() => Object.keys(files).sort(), [files]);
  const [selected, setSelected] = useState<string | null>(paths[0] ?? null);
  const current = selected && files[selected] !== undefined ? selected : (paths[0] ?? null);
  if (!current) return <Empty>No files yet.</Empty>;
  return (
    <div className="file-viewer">
      <ul className="file-tree">
        {paths.map((path) => (
          <li key={path}>
            <button type="button" className={path === current ? "active" : ""} onClick={() => setSelected(path)}>
              {path}
            </button>
          </li>
        ))}
      </ul>
      <pre className="code" aria-label={`Contents of ${current}`}>
        <code>{files[current]}</code>
      </pre>
    </div>
  );
}

const AGENT_ICONS: Record<string, string> = {
  planner: "🧭",
  developer: "💻",
  tester: "🧪",
  debugger: "🔧",
  reviewer: "🛡️",
  github: "🔀",
  human: "👤",
  orchestrator: "⚙️",
  memory: "🧠",
};

export function Timeline({ events }: { events: TaskEvent[] }) {
  if (events.length === 0) return <Empty>Waiting for the first event…</Empty>;
  return (
    <ol className="timeline">
      {events.map((event) => (
        <li key={event.id} className={`tl-${event.kind}`}>
          <span className="tl-icon" aria-hidden="true">
            {AGENT_ICONS[event.agent] ?? "•"}
          </span>
          <div>
            <div className="tl-meta">
              <strong>{event.agent}</strong> · {event.kind} · {new Date(event.created_at).toLocaleTimeString()}
            </div>
            <div className="tl-message">{event.message}</div>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function UsageTable({ calls }: { calls: LLMCall[] }) {
  if (calls.length === 0) return <Empty>No LLM calls yet.</Empty>;
  const total = calls.reduce(
    (acc, c) => ({
      prompt: acc.prompt + c.prompt_tokens,
      completion: acc.completion + c.completion_tokens,
      cost: acc.cost + c.cost_usd,
    }),
    { prompt: 0, completion: 0, cost: 0 },
  );
  return (
    <Card title="LLM calls">
      <table className="table">
        <thead>
          <tr>
            <th>Agent</th>
            <th>Model</th>
            <th>Prompt</th>
            <th>Completion</th>
            <th>Cost</th>
            <th>Latency</th>
            <th>Result</th>
          </tr>
        </thead>
        <tbody>
          {calls.map((c) => (
            <tr key={c.id}>
              <td>{c.agent}</td>
              <td>
                <code>{c.model_key}</code>
              </td>
              <td>{formatTokens(c.prompt_tokens)}</td>
              <td>{formatTokens(c.completion_tokens)}</td>
              <td>{formatCost(c.cost_usd)}</td>
              <td>{(c.latency_ms / 1000).toFixed(1)}s</td>
              <td title={c.error ?? ""}>{c.success ? "ok" : "error"}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={2}>Total</td>
            <td>{formatTokens(total.prompt)}</td>
            <td>{formatTokens(total.completion)}</td>
            <td>{formatCost(total.cost)}</td>
            <td colSpan={2} />
          </tr>
        </tfoot>
      </table>
    </Card>
  );
}
