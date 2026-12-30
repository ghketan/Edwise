import React, { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { usersApi } from '../../api/users';
import AcademicSelection, { useAcademicSelection } from '../../components/AcademicSelection';
import { extractApiError } from '../../utils/format';

export default function CoordinatorAccess() {
  const { userId } = useParams();
  const selection = useAcademicSelection({ includeSubjects: false });
  const { class_id, section_id } = selection.context;
  const [access, setAccess] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  useEffect(() => {
    let active = true;
    setAccess(null);
    setError('');
    usersApi.coordinatorAccess(userId).then(result => { if (active) setAccess(result); })
      .catch(err => { if (active) setError(extractApiError(err)); });
    return () => { active = false; };
  }, [userId]);

  async function change(request, success) {
    setBusy(true);
    setMessage('');
    setError('');
    try { setAccess(await request()); setMessage(success); }
    catch (err) { setError(extractApiError(err)); }
    finally { setBusy(false); }
  }

  return <div className="space-y-5">
    <header>
      <Link to="/admin/users" className="text-sm font-medium text-indigo-700 underline">User accounts</Link>
      <h1 className="mt-2 text-2xl font-semibold">Coordinator access</h1>
      {access && <p className="mt-1 text-sm text-slate-600">{access.username}</p>}
    </header>
    {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{error}</p>}
    {message && <p role="status" className="text-sm text-emerald-800">{message}</p>}
    {access && <>
      <form className="rounded-xl border bg-white p-4 sm:p-6" onSubmit={event => {
        event.preventDefault();
        change(() => usersApi.grantCoordinatorAccess(userId, { class_id, section_id }), 'Assignment granted.');
      }}>
        <fieldset disabled={busy} className="space-y-3">
          <h2 className="text-lg font-semibold">Grant access</h2>
          <AcademicSelection selection={selection} scopeOnly />
          <p className="text-sm text-slate-600">Choose a section to limit access. All sections grants access across the class.</p>
          <button disabled={!class_id} className="rounded-md bg-indigo-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-45">Grant access</button>
        </fieldset>
      </form>
      <section className="rounded-xl border bg-white p-4 sm:p-6">
        <h2 className="mb-2 text-lg font-semibold">Current assignments</h2>
        {access.assignments.length ? <ul className="divide-y">
          {access.assignments.map(item => <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span>{item.session_name} · <strong>{item.class_name}</strong> · {item.section_name || 'All sections'}</span>
            <button type="button" disabled={busy} className="rounded-md border border-red-200 px-3 py-1 text-red-800"
              aria-label={`Revoke access to ${item.class_name} ${item.section_name || 'all sections'}`}
              onClick={() => change(() => usersApi.revokeCoordinatorAccess(userId, item.id), 'Assignment revoked.')}>Revoke</button>
          </li>)}
        </ul> : <p className="text-sm text-slate-600">This coordinator has no assigned classes or sections.</p>}
      </section>
    </>}
  </div>;
}
