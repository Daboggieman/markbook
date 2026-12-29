import { NavLink, Outlet, useNavigate } from "react-router";

import { hasPermission, useAuth } from "../auth/AuthContext";

interface NavItem {
  to: string;
  label: string;
  /** The permission that makes the item visible — UX filter only. */
  permission?: string;
  /** Universal-system console: only the markbook operator sees it. */
  superAdminOnly?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Dashboard" },
  { to: "/academic", label: "Academic", permission: "academic.view" },
  { to: "/students", label: "Students", permission: "students.view" },
  { to: "/assessments", label: "Assessments", permission: "assessments.view" },
  { to: "/users", label: "Users", permission: "users.view" },
  { to: "/roles", label: "Roles", permission: "roles.view" },
  { to: "/reports", label: "Reports", permission: "reports.view" },
  // self-service: every signed-in user owns devices
  { to: "/devices", label: "Devices" },
  // the universal governing console (Phase 8) — operator only
  { to: "/system", label: "System", superAdminOnly: true },
];

export function ShellPage() {
  const { profile, logout } = useAuth();
  const navigate = useNavigate();

  const visible = NAV_ITEMS.filter(
    (item) =>
      (!item.permission || hasPermission(profile, item.permission)) &&
      (!item.superAdminOnly || profile?.is_super_admin),
  );

  return (
    <div className="app-shell">
      <nav className="app-nav" aria-label="Main">
        <p className="brand">
          Markbook
          <span className="flag" aria-hidden="true"></span>
        </p>
        <ul>
          {visible.map((item) => (
            <li key={item.to}>
              <NavLink to={item.to} end={item.to === "/"}>
                {item.label}
              </NavLink>
            </li>
          ))}
        </ul>
        <p className="nav-foot">School records</p>
      </nav>
      <main className="app-main">
        <header className="app-bar">
          <p className="who">
            Signed in as <strong>{profile?.username}</strong>
            {profile?.email ? <> · {profile.email}</> : null}
          </p>
          <button
            type="button"
            onClick={async () => {
              await logout();
              navigate("/login");
            }}
          >
            Sign out
          </button>
        </header>
        <Outlet />
      </main>
    </div>
  );
}
