import { NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

export function ProtectedLayout() {
  const { session, loading, logout, can } = useAuth();
  const location = useLocation();

  if (loading) return <div className="splash">Loading…</div>;
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <img src="/favicon.svg" alt="" width={28} height={28} />
          <span>DevAgent AI</span>
        </div>
        <nav>
          <NavLink to="/tasks" end>
            Tasks
          </NavLink>
          {can("task:create") && <NavLink to="/tasks/new">New task</NavLink>}
          {can("metrics:read") && <NavLink to="/metrics">Metrics</NavLink>}
          {can("user:manage") && <NavLink to="/users">Users</NavLink>}
        </nav>
        <div className="sidebar-footer">
          <div className="who">
            <div className="who-email">{session.user.email}</div>
            <div className="who-role">{session.user.role}</div>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={logout}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="content">
        <Outlet />
      </main>
    </div>
  );
}
