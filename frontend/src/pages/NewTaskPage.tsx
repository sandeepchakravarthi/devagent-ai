import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { ModelSelection, ModelsResponse } from "../api/types";
import { ModelPicker } from "../components/ModelPicker";
import { Card, ErrorBanner } from "../components/ui";

const EXAMPLES = [
  "Create a FastAPI login API with JWT authentication, bcrypt password hashing and unit tests.",
  "Write a Python library that validates and normalises Indian phone numbers, with pytest tests.",
  "Build a FastAPI CRUD API for a todo list using in-memory storage, with full test coverage.",
];

function cleanSelection(selection: ModelSelection): ModelSelection | undefined {
  const agents = selection.agents ?? {};
  if (!selection.default_model && Object.keys(agents).length === 0) return undefined;
  return { default_model: selection.default_model || null, agents };
}

export function NewTaskPage() {
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState("");
  const [title, setTitle] = useState("");
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [selection, setSelection] = useState<ModelSelection>({ default_model: null, agents: {} });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .models()
      .then(setModels)
      .catch((err: Error) => setError(err.message));
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const task = await api.createTask(prompt, title || undefined, cleanSelection(selection));
      navigate(`/tasks/${task.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the task");
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>New task</h1>
          <p className="muted">
            Describe what to build. The agents plan it, write code and tests, run them in an isolated sandbox, fix
            failures, review security and open a pull request after your approval.
          </p>
        </div>
      </header>
      <ErrorBanner message={error} />
      <form onSubmit={submit} className="stack">
        <Card title="Request">
          <label className="field">
            <span>What should the agents build?</span>
            <textarea
              required
              minLength={10}
              rows={7}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Create a FastAPI login API with JWT authentication and unit tests."
            />
          </label>
          <div className="examples">
            {EXAMPLES.map((example) => (
              <button type="button" key={example} className="chip" onClick={() => setPrompt(example)}>
                {example.slice(0, 48)}…
              </button>
            ))}
          </div>
          <label className="field">
            <span>Title (optional)</span>
            <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
          </label>
        </Card>
        <Card title="Models">
          {models ? <ModelPicker models={models} value={selection} onChange={setSelection} /> : <p>Loading models…</p>}
        </Card>
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={busy || prompt.trim().length < 10}>
            {busy ? "Starting…" : "Start agents"}
          </button>
        </div>
      </form>
    </div>
  );
}
