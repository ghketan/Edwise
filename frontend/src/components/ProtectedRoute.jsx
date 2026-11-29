import React from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { getAccessToken } from '../api/tokenStore';

export default function ProtectedRoute({ allowedRoles }) {
  const { user, token, loading } = useAuth();
  const location = useLocation();
  const currentToken = token || getAccessToken();
  let cachedUser = null;
  try {
    cachedUser = JSON.parse(sessionStorage.getItem('edwise_user') || 'null');
  } catch {
    cachedUser = null; // corrupted cache: treat as signed out instead of crashing the app
  }
  // Note: role checks here only decide which screens to show; the API enforces every permission.
  const currentUser = user || cachedUser;

  if (loading && !currentToken) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50">
        <div className="flex flex-col items-center gap-2">
          <div className="w-8 h-8 border-3 border-indigo-600 border-t-transparent rounded-full animate-spin" />
          <p className="text-xs text-slate-500 font-medium">Validating session...</p>
        </div>
      </div>
    );
  }

  if (!currentToken || !currentUser) {
    return <Navigate to="/login" replace />;
  }

  // A password chosen by someone else (new account / admin reset) must be replaced first.
  if (currentUser.must_change_password && location.pathname !== '/account/password') {
    return <Navigate to="/account/password" replace />;
  }

  if (allowedRoles && !allowedRoles.includes(currentUser.role)) {
    // Redirect to respective home
    if (currentUser.role === 'ADMINISTRATOR') return <Navigate to="/admin" replace />;
    if (currentUser.role === 'TEACHER') return <Navigate to="/teacher" replace />;
    if (currentUser.role === 'STUDENT') return <Navigate to="/student" replace />;
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}

