import { Navigate, Outlet, Route, Routes } from "react-router";

import { useAuth } from "./auth/AuthContext";
import { AcademicPage } from "./pages/AcademicPage";
import { AssessmentsPage } from "./pages/AssessmentsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DevicesPage } from "./pages/DevicesPage";
import { LoginPage } from "./pages/LoginPage";
import { ReportsPage } from "./pages/ReportsPage";
import { RolesPage } from "./pages/RolesPage";
import { ScoreSheetPage } from "./pages/ScoreSheetPage";
import { ShellPage } from "./pages/ShellPage";
import { StudentDetailPage } from "./pages/StudentDetailPage";
import { StudentsPage } from "./pages/StudentsPage";
import { SystemPage } from "./pages/SystemPage";
import { UsersPage } from "./pages/UsersPage";

function RequireAuth() {
  const { profile, booting } = useAuth();
  if (booting) return <p role="status">Signing in…</p>;
  if (!profile) return <Navigate to="/login" replace />;
  return <Outlet />;
}

/** Mirror of RequireAuth: a signed-in actor has no business on /login. */
function LoginRoute() {
  const { profile, booting } = useAuth();
  if (booting) return <p role="status">Signing in…</p>;
  if (profile) return <Navigate to="/" replace />;
  return <LoginPage />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<RequireAuth />}>
        <Route path="/" element={<ShellPage />}>
          <Route index element={<DashboardPage />} />
          <Route path="academic" element={<AcademicPage />} />
          <Route path="students" element={<StudentsPage />} />
          <Route path="students/:studentId" element={<StudentDetailPage />} />
          <Route path="assessments" element={<AssessmentsPage />} />
          <Route path="assessments/:assessmentId/sheet" element={<ScoreSheetPage />} />
          <Route path="users" element={<UsersPage />} />
          <Route path="roles" element={<RolesPage />} />
          <Route path="reports" element={<ReportsPage />} />
          <Route path="devices" element={<DevicesPage />} />
          <Route path="system" element={<SystemPage />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
