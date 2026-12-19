import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Card, ErrorBanner } from "../components/ui";

const ROLES = ["admin", "reviewer", "developer", "viewer"];

export function UsersPage() {
  const { session } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("developer");

  const load = useCallback(() => {
    api
      .listUsers()
      .then(setUsers)
      .catch((err: Error) => setError(err.message));
  }, []);

  useEffect(load, [load]);

  async function create(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await api.createUser(email, password, role);
      setEmail("");
      setPassword("");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create user");
    }
  }

  async function update(user: User, patch: { role?: string; is_active?: boolean }) {
    setError(null);
    try {
      await api.updateUser(user.id, patch);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    }
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Users</h1>
          <p className="muted">
            Roles: <b>admin</b> everything · <b>reviewer</b> approves plans and PRs · <b>developer</b> creates tasks ·{" "}
            <b>viewer</b> read-only.
          </p>
        </div>
      </header>
      <ErrorBanner message={error} />
      <Card title="Add user">
        <form className="inline-form" onSubmit={create}>
          <input type="email" required placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          <input
            type="password"
            required
            minLength={10}
            placeholder="password (10+ chars)"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <select value={role} onChange={(e) => setRole(e.target.value)} aria-label="Role">
            {ROLES.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
          <button className="btn btn-primary" type="submit">
            Add
          </button>
        </form>
      </Card>
      <Card title="All users">
        <table className="table">
          <thead>
            <tr>
              <th>Email</th>
              <th>Role</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>
                  <select
                    aria-label={`Role of ${u.email}`}
                    value={u.role}
                    disabled={u.id === session?.user.id}
                    onChange={(e) => void update(u, { role: e.target.value })}
                  >
                    {ROLES.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </td>
                <td>{u.is_active ? "active" : "disabled"}</td>
                <td>
                  {u.id !== session?.user.id && (
                    <button type="button" className="btn btn-sm" onClick={() => void update(u, { is_active: !u.is_active })}>
                      {u.is_active ? "Disable" : "Enable"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
