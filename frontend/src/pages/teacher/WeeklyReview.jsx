import React, { useState } from 'react';
import { reportsApi } from '../../api/reports';
import { studentSupportApi } from '../../api/studentSupport';
import AcademicSelection, { schoolField, useAcademicSelection } from '../../components/AcademicSelection';
import ReviewEvidence from '../../components/ReviewEvidence';
import { extractApiError, formatDateOnly, getLocalDateString } from '../../utils/format';

const statuses = { assigned: 'Assigned', action_taken: 'Awaiting check-in', checked: 'Checked', dismissed: 'Dismissed' };
const button = 'rounded-md bg-indigo-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-45';
const secondary = 'rounded-md border border-slate-300 px-3 py-2 text-sm font-medium disabled:opacity-45';
const days = window => `${formatDateOnly(window.start)} – ${formatDateOnly(window.end)}`;

function WeekCases({ window, title }) {
  return <section className="space-y-3 rounded-xl border bg-white p-4 sm:p-6">
    <h2 className="text-lg font-semibold">{title}</h2>
    {window.cases.length ? <ul className="divide-y">
      {window.cases.map(item => <li key={item.id} className="space-y-2 py-3 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="font-semibold">{item.student_name}</h3>
            <p className="text-slate-600">{item.admission_number} · {item.section_name || 'Unsectioned'} · {item.teacher_name || 'Unassigned'}</p>
          </div>
          <span className={item.overdue ? 'font-semibold text-amber-800' : 'font-medium'}>
            {statuses[item.status]}{item.overdue && ' · Overdue'}
          </span>
        </div>
        <p className="text-slate-600">Case #{item.id}{item.deadline && ` · Due ${formatDateOnly(item.deadline)}`}
          {item.activity.length > 0 && ` · ${item.activity.join(', ')}`}</p>
        <ReviewEvidence evidence={item.evidence} />
      </li>)}
    </ul> : <p className="text-sm text-slate-600">No cases in this window.</p>}
  </section>;
}

export default function WeeklyReview() {
  const selection = useAcademicSelection();
  const [weekEnd, setWeekEnd] = useState('');
  const [loaded, setLoaded] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [showPrevious, setShowPrevious] = useState(false);

  async function run(label, task) {
    setError('');
    setBusy(label);
    try { await task(); }
    catch (err) { setError(extractApiError(err)); }
    finally { setBusy(''); }
  }

  function load(event) {
    event.preventDefault();
    setLoaded(null);
    return run('Loading weekly review…', async () => {
      const { class_id, session_id, subject_id, section_id } = selection.context;
      const query = { class_id, session_id, subject_id, section_id, week_end: weekEnd || null };
      const report = await studentSupportApi.weeklyReview(query);
      setLoaded({ report, query: { ...query, week_end: report.current.end } });
    });
  }

  const report = loaded?.report;
  return <div className="space-y-5">
    <header><h1 className="text-2xl font-semibold">Weekly review</h1>
      <p className="mt-1 text-sm text-slate-600">Compare student-support activity and record coverage across two seven-day windows.</p></header>
    {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{error}</p>}
    {busy && <p role="status" className="text-sm text-slate-600">{busy}</p>}
    <form className="rounded-xl border bg-white p-4 sm:p-6" onSubmit={load}>
      <fieldset disabled={Boolean(busy)} className="space-y-4">
        <AcademicSelection selection={{ ...selection, choose: event => { selection.choose(event); setLoaded(null); } }} />
        <div className="flex flex-wrap items-end gap-3">
          <label className="space-y-1 text-sm font-medium">Week ending
            <input type="date" className={schoolField} value={weekEnd} max={getLocalDateString()} onChange={event => {
              setWeekEnd(event.target.value); setLoaded(null);
            }} />
          </label>
          <button disabled={!selection.context.class_id || !selection.context.subject_id} className={button}>Load weekly review</button>
        </div>
      </fieldset>
    </form>
    {report && <>
      <section className="space-y-3 rounded-xl border bg-white p-4 sm:p-6" aria-labelledby="weekly-summary">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="weekly-summary" className="text-lg font-semibold">{report.class_name} · {report.subject_name}</h2>
            <p className="text-sm text-slate-600">{report.session_name} · {report.section_names.join(', ')} · {report.roster_size} students in the active roster</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button disabled={Boolean(busy)} className={secondary} onClick={() =>
              run('Preparing PDF…', () => reportsApi.downloadWeekly('pdf', loaded.query))}>Download PDF</button>
            <button disabled={Boolean(busy)} className={secondary} onClick={() =>
              run('Preparing Excel…', () => reportsApi.downloadWeekly('excel', loaded.query))}>Download Excel</button>
          </div>
        </div>
        {report.synthetic && <p className="text-sm text-amber-800">Includes synthetic demonstration data.</p>}
        <div className="overflow-auto">
          <table className="w-full min-w-[510px] text-left text-sm">
            <thead className="bg-slate-100"><tr>
              <th scope="col" className="p-2">Measure</th>
              <th scope="col" className="p-2">Current · {days(report.current)}</th>
              <th scope="col" className="p-2">Previous · {days(report.previous)}</th>
              <th scope="col" className="p-2">Change</th>
            </tr></thead>
            <tbody className="divide-y tabular-nums">{report.metrics.map(metric => <tr key={metric.label}>
              <th scope="row" className="p-2 font-medium">{metric.label}</th>
              <td className="p-2">{metric.current}</td><td className="p-2">{metric.previous}</td>
              <td className="p-2">{metric.current > metric.previous ? '+' : ''}{metric.current - metric.previous}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {report.notes.map(note => <p key={note} className="text-sm text-slate-600">{note}</p>)}
      </section>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={secondary} aria-pressed={!showPrevious} onClick={() => setShowPrevious(false)}>Current week cases</button>
        <button type="button" className={secondary} aria-pressed={showPrevious} onClick={() => setShowPrevious(true)}>Previous week cases</button>
      </div>
      <WeekCases window={showPrevious ? report.previous : report.current} title={showPrevious ? 'Previous week' : 'Current week'} />
    </>}
  </div>;
}
