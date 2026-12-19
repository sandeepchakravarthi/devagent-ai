import type { ModelSelection, ModelsResponse } from "../api/types";

const AGENTS = ["planner", "developer", "debugger", "reviewer"] as const;

interface Props {
  models: ModelsResponse;
  value: ModelSelection;
  onChange: (value: ModelSelection) => void;
}

function optionLabel(m: ModelsResponse["models"][number]): string {
  const where = m.local ? "local" : "cloud";
  return `${m.display_name} · ${where}${m.available ? "" : " · API key missing"}`;
}

/** Lets a user pick local or cloud models for the whole task or per agent. */
export function ModelPicker({ models, value, onChange }: Props) {
  if (!models.can_override) {
    return (
      <p className="muted">
        Models are set by the administrator (default: <code>{models.default_model}</code>).
      </p>
    );
  }
  const agents = value.agents ?? {};
  const local = models.models.filter((m) => m.local);
  const cloud = models.models.filter((m) => !m.local);

  const options = (
    <>
      <optgroup label="Local models (private, free)">
        {local.map((m) => (
          <option key={m.key} value={m.key} disabled={!m.available}>
            {optionLabel(m)}
          </option>
        ))}
      </optgroup>
      <optgroup label="Cloud models">
        {cloud.map((m) => (
          <option key={m.key} value={m.key} disabled={!m.available}>
            {optionLabel(m)}
          </option>
        ))}
      </optgroup>
    </>
  );

  return (
    <div className="model-picker">
      <label className="field">
        <span>Model for all agents</span>
        <select
          aria-label="Model for all agents"
          value={value.default_model ?? ""}
          onChange={(e) => onChange({ ...value, default_model: e.target.value || null })}
        >
          <option value="">Use configured defaults</option>
          {options}
        </select>
      </label>
      <details>
        <summary>Choose a model per agent</summary>
        <div className="grid-2">
          {AGENTS.map((agent) => (
            <label className="field" key={agent}>
              <span>
                {agent} <small className="muted">(default: {models.agents[agent]?.model})</small>
              </span>
              <select
                aria-label={`Model for ${agent}`}
                value={agents[agent] ?? ""}
                onChange={(e) => {
                  const next = { ...agents };
                  if (e.target.value) next[agent] = e.target.value;
                  else delete next[agent];
                  onChange({ ...value, agents: next });
                }}
              >
                <option value="">Same as above</option>
                {options}
              </select>
            </label>
          ))}
        </div>
      </details>
    </div>
  );
}
