import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound, CheckCircle, AlertCircle } from 'lucide-react';
import { authApi } from '../api/auth';
import { useAuth } from '../context/AuthContext';
import { extractApiError } from '../utils/format';

const MAX_PASSWORD_BYTES = 72; // bcrypt limit: counted in bytes, not characters

export default function ChangePassword() {
  const { user, role, applyTokenResponse, mustChangePassword } = useAuth();
  const navigate = useNavigate();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  const homePath = role === 'ADMINISTRATOR' ? '/admin' : role === 'TEACHER' ? '/teacher' : '/student';

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    if (next.length < 8) return setError('The new password must be at least 8 characters.');
    if (new TextEncoder().encode(next).length > MAX_PASSWORD_BYTES) {
      return setError('The new password is too long (72 bytes maximum; non-English characters count for more than one).');
    }
    if (next !== confirm) return setError('The new password and its confirmation do not match.');
    if (next === current) return setError('The new password must be different from the current one.');

    setBusy(true);
    try {
      const res = await authApi.changePassword(current, next);
      applyTokenResponse(res); // other devices are signed out; this session continues
      setDone(true);
      setCurrent('');
      setNext('');
      setConfirm('');
      setTimeout(() => navigate(homePath, { replace: true }), 1200);
    } catch (err) {
      setError(extractApiError(err, 'Could not change the password.'));
    } finally {
      setBusy(false);
    }
  };

  const inputClass =
    'mt-1 block w-full px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white text-slate-900 focus:outline-none focus:ring-2 focus:ring-indigo-500';

  return (
    <div className="max-w-md mx-auto space-y-4">
      <div className="flex items-center gap-2 text-indigo-700">
        <KeyRound className="w-5 h-5" />
        <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100 tracking-tight">Change password</h1>
      </div>

      {mustChangePassword && (
        <div className="p-3 rounded-lg text-xs bg-amber-50 text-amber-900 border border-amber-200">
          Your password was set by an administrator. Please choose your own password to continue.
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg text-xs flex items-center gap-2 bg-rose-50 text-rose-800 border border-rose-200">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {done && (
        <div className="p-3 rounded-lg text-xs flex items-center gap-2 bg-emerald-50 text-emerald-800 border border-emerald-200">
          <CheckCircle className="w-4 h-4 shrink-0" />
          <span>Password changed. Your other sessions were signed out.</span>
        </div>
      )}

      <form onSubmit={submit} className="space-y-3 bg-white dark:bg-slate-900 rounded-xl border border-slate-200 p-5 shadow-sm">
        <p className="text-xs text-slate-500">Signed in as <strong>{user?.username}</strong></p>
        <label className="block text-xs font-medium text-slate-700">
          Current password
          <input type="password" autoComplete="current-password" required value={current}
                 onChange={(e) => setCurrent(e.target.value)} className={inputClass} />
        </label>
        <label className="block text-xs font-medium text-slate-700">
          New password
          <input type="password" autoComplete="new-password" required minLength={8} value={next}
                 onChange={(e) => setNext(e.target.value)} className={inputClass} />
        </label>
        <label className="block text-xs font-medium text-slate-700">
          Confirm new password
          <input type="password" autoComplete="new-password" required minLength={8} value={confirm}
                 onChange={(e) => setConfirm(e.target.value)} className={inputClass} />
        </label>
        <button type="submit" disabled={busy}
                className="w-full py-2 rounded-lg bg-indigo-600 text-white text-sm font-medium hover:bg-indigo-700 disabled:opacity-60">
          {busy ? 'Saving…' : 'Change password'}
        </button>
      </form>
    </div>
  );
}
