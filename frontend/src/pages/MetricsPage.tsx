import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { MetricsSummary } from "../api/types";
import { Card, Empty, ErrorBanner, Stat, formatCost, formatTokens } from "../components/ui";

function Bar({ value, max }: { value: number; max: number }) {
  const width = max > 0 ? Math.max(2, Math.round((value / max) * 100)) : 0;
  return (
    <div className="bar" aria-hidden="true">
      <div style={{ width: `${width}%` }} />
    </div>
  );
}

export function MetricsPage() {
  const [data, setData] = useState<MetricsSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () =>
      api
        .metrics()
        .then(setData)
        .catch((err: Error) => setError(err.message));
    void load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, []);

  if (!data) return <div className="page">{error ? <ErrorBanner message={error} /> : <Empty>Loading…</Empty>}</div>;
  const maxAgentTokens = Math.max(0, ...data.per_agent.map((a) => a.tokens));

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Metrics</h1>
          <p className="muted">Execution monitoring across all tasks: outcomes, tokens, cost and latency.</p>
        </div>
      </header>
      <div className="stats">
        <Stat label="Tasks" value={data.tasks_total} />
        <Stat
          label="Success rate"
          value={data.success_rate == null ? "—" : `${Math.round(data.success_rate * 100)}%`}
          hint="completed / (completed + failed)"
        />
        <Stat label="Tokens" value={formatTokens(data.prompt_tokens + data.completion_tokens)} />
        <Stat label="Cost" value={formatCost(data.cost_usd)} />
        <Stat label="Avg. debug attempts" value={data.avg_debug_attempts} />
      </div>
      <div className="grid-2">
        <Card title="Tasks by status">
          <table className="table">
            <tbody>
              {Object.entries(data.tasks_by_status).map(([status, count]) => (
                <tr key={status}>
                  <td>{status}</td>
                  <td className="num">{count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card title="Tokens by agent">
          {data.per_agent.length === 0 ? (
            <Empty>No calls yet.</Empty>
          ) : (
            data.per_agent.map((a) => (
              <div key={a.agent} className="bar-row">
                <span>{a.agent}</span>
                <Bar value={a.tokens} max={maxAgentTokens} />
                <span className="num">{formatTokens(a.tokens)}</span>
              </div>
            ))
          )}
        </Card>
      </div>
      <Card title="Models">
        {data.per_model.length === 0 ? (
          <Empty>No calls yet.</Empty>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Model</th>
                <th>Calls</th>
                <th>Failures</th>
                <th>Prompt</th>
                <th>Completion</th>
                <th>Cost</th>
                <th>Avg latency</th>
              </tr>
            </thead>
            <tbody>
              {data.per_model.map((m) => (
                <tr key={m.model_key}>
                  <td>
                    <code>{m.model_key}</code>
                  </td>
                  <td>{m.calls}</td>
                  <td>{m.failures}</td>
                  <td>{formatTokens(m.prompt_tokens)}</td>
                  <td>{formatTokens(m.completion_tokens)}</td>
                  <td>{formatCost(m.cost_usd)}</td>
                  <td>{(m.avg_latency_ms / 1000).toFixed(1)}s</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
