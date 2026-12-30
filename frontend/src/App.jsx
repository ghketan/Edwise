import { showModels } from './features';
import React, { Suspense, lazy, useState } from 'react';
import { BrowserRouter, Routes, Route, Navigate, Outlet } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
import Navbar from './components/Navbar';
import Sidebar from './components/Sidebar';
import { roleHome } from './utils/roleHome';

// Route-level code splitting keeps initial download small and loads heavy chart/admin modules on demand.
const Login = lazy(() => import('./pages/Login'));
const LegalDocument = lazy(() => import('./pages/LegalDocument'));
const ChangePassword = lazy(() => import('./pages/ChangePassword'));

const AdminDashboard = lazy(() => import('./pages/admin/AdminDashboard'));
const UserManagement = lazy(() => import('./pages/admin/UserManagement'));
const CoordinatorAccess = lazy(() => import('./pages/admin/CoordinatorAccess'));
const SetupClasses = lazy(() => import('./pages/admin/SetupClasses'));
const RosterImport = lazy(() => import('./pages/admin/RosterImport'));
const SchoolImports = lazy(() => import('./pages/admin/SchoolImports'));
const RecommendationRules = lazy(() => import('./pages/admin/RecommendationRules'));
const ModelRegistry = lazy(() => import('./pages/admin/ModelRegistry'));
const AuditLogs = lazy(() => import('./pages/admin/AuditLogs'));

const TeacherDashboard = lazy(() => import('./pages/teacher/TeacherDashboard'));
const AttendanceEntry = lazy(() => import('./pages/teacher/AttendanceEntry'));
const MarksEntry = lazy(() => import('./pages/teacher/MarksEntry'));
const StudentDetail = lazy(() => import('./pages/teacher/StudentDetail'));
const TeacherAssignments = lazy(() => import('./pages/teacher/Assignments'));
const AnalyticsReports = lazy(() => import('./pages/teacher/AnalyticsReports'));
const StudentSupport = lazy(() => import('./pages/teacher/StudentSupport'));
const WeeklyReview = lazy(() => import('./pages/teacher/WeeklyReview'));

const StudentDashboard = lazy(() => import('./pages/student/StudentDashboard'));
const StudentAssignments = lazy(() => import('./pages/student/StudentAssignments'));

function RouteLoadingFallback() {
  return (
    <div className="min-h-[40vh] flex items-center justify-center">
      <div className="w-7 h-7 border-4 border-indigo-600 border-t-transparent rounded-full animate-spin" />
    </div>
  );
}

// Main App Layout with Navbar, Sidebar, Session Recovery Banner & Ambient Glow
function AppLayout() {
  const { sessionSuspended, sessionSuspensionReason, retrySessionRecovery, logout } = useAuth();
  const [retrying, setRetrying] = useState(false);

  const handleRetry = async () => {
    setRetrying(true);
    try {
      await retrySessionRecovery();
    } finally {
      setRetrying(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-canvas-slate dark:bg-[#070e1b] text-on-surface dark:text-slate-100 overflow-x-hidden relative transition-colors duration-200">
      {/* Atmospheric depth glows from Academic Glass Analytics */}
      <div className="ambient-glow-cyan"></div>
      <div className="ambient-glow-indigo"></div>

      <Navbar />
      {sessionSuspended && (
        <div
          role="alert"
          className="relative z-20 bg-amber-50 border-b border-amber-200 text-amber-900 px-4 py-2.5 text-xs"
        >
          <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-2">
            <span>
              <strong>Connection interrupted:</strong>{' '}
              {sessionSuspensionReason || 'Protected actions are paused to protect your unsaved work.'}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleRetry}
                disabled={retrying}
                className="px-3 py-1 rounded-md bg-amber-600 hover:bg-amber-700 text-white font-semibold disabled:opacity-50"
              >
                {retrying ? 'Reconnecting...' : 'Retry Connection'}
              </button>
              <button
                type="button"
                onClick={() => logout()}
                className="px-3 py-1 rounded-md border border-amber-300 bg-white hover:bg-amber-100 text-amber-900 font-semibold"
              >
                Sign Out
              </button>
            </div>
          </div>
        </div>
      )}
      <div className="flex-1 flex flex-col md:flex-row max-w-7xl w-full mx-auto min-w-0 relative z-10">
        <Sidebar />
        <main className="flex-1 min-w-0 p-4 sm:p-6 overflow-y-auto overflow-x-hidden">
          <Suspense fallback={<RouteLoadingFallback />}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  );
}

// Root redirector based on authenticated user's role
function RoleRedirect() {
  const { user, loading } = useAuth();
  if (loading) return null;
  return <Navigate to={roleHome(user?.role)} replace />;
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Suspense fallback={<RouteLoadingFallback />}>
          <Routes>
            {/* Public login & student self-registration */}
            <Route path="/login" element={<Login />} />
            <Route path="/privacy" element={<LegalDocument defaultType="privacy" />} />
            <Route path="/terms" element={<LegalDocument defaultType="terms" />} />

            {/* Protected Application Routes */}
            <Route element={<ProtectedRoute />}>
              <Route element={<AppLayout />}>
                <Route path="/" element={<RoleRedirect />} />
                <Route path="/account/password" element={<ChangePassword />} />

                {/* Administrator routes */}
                <Route element={<ProtectedRoute allowedRoles={['ADMINISTRATOR']} />}>
                  <Route path="/admin" element={<AdminDashboard />} />
                  <Route path="/admin/users" element={<UserManagement />} />
                  <Route path="/admin/users/:userId/coordinator-scope" element={<CoordinatorAccess />} />
                  <Route path="/admin/setup" element={<SetupClasses />} />
                  <Route path="/admin/roster" element={<RosterImport />} />
                  <Route path="/admin/imports" element={<SchoolImports />} />
                  {showModels && <>
                  <Route path="/admin/rules" element={<RecommendationRules />} />
                  <Route path="/admin/models" element={<ModelRegistry />} />
                  </>}
                  <Route path="/admin/audit" element={<AuditLogs />} />
                </Route>

                <Route element={<ProtectedRoute allowedRoles={['TEACHER', 'COORDINATOR', 'ADMINISTRATOR']} />}>
                  <Route path="/student-support" element={<StudentSupport />} />
                </Route>
                <Route element={<ProtectedRoute allowedRoles={['COORDINATOR', 'ADMINISTRATOR']} />}>
                  <Route path="/student-support/weekly-review" element={<WeeklyReview />} />
                </Route>

                {/* Teacher routes (also accessible to admin) */}
                <Route element={<ProtectedRoute allowedRoles={['TEACHER', 'ADMINISTRATOR']} />}>
                  <Route path="/teacher" element={<TeacherDashboard />} />
                  <Route path="/teacher/attendance" element={<AttendanceEntry />} />
                  <Route path="/teacher/marks" element={<MarksEntry />} />
                  <Route path="/teacher/students/:studentId" element={<StudentDetail />} />
                  <Route path="/teacher/assignments" element={<TeacherAssignments />} />
                  <Route path="/teacher/analytics" element={<AnalyticsReports />} />
                </Route>

                {/* Student routes */}
                <Route element={<ProtectedRoute allowedRoles={['STUDENT']} />}>
                  <Route path="/student" element={<StudentDashboard />} />
                  <Route path="/student/assignments" element={<StudentAssignments />} />
                </Route>
              </Route>
            </Route>

            {/* Fallback */}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Suspense>
      </BrowserRouter>
    </AuthProvider>
  );
}
