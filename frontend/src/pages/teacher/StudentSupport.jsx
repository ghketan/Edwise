import React, { useState } from 'react';
import AcademicSelection, { schoolField, useAcademicSelection } from '../../components/AcademicSelection';
import { studentSupportApi } from '../../api/studentSupport';
import { useAuth } from '../../context/AuthContext';
import { extractApiError, formatDateOnly, formatUtcTimestamp, getLocalDateString } from '../../utils/format';

const statuses = { assigned: 'Assigned', action_taken: 'Awaiting check-in', checked: 'Checked', dismissed: 'Dismissed' };
const outcomes = { improved: 'Improved', unchanged: 'Unchanged', needs_support: 'Needs more support', insufficient_evidence: 'Insufficient evidence' };
const eventLabels = { assign: 'Assigned', dismiss: 'Dismissed', action_taken: 'Action recorded', check_in: 'Check-in recorded', reopen: 'Reopened', reassign: 'Reassigned' };
const defaultRules = { days: 45, attendance_below: 80, min_attendance: 5, marks_drop: 10, as_of: '' };
const rulesFields = [
  ['days', 'Review window (days)', 7, 120], ['attendance_below', 'Attendance below (%)', 1, 100],
  ['min_attendance', 'Minimum recorded sessions', 1, 60], ['marks_drop', 'Marks drop (percentage points)', 1, 100],
];
const primary = 'rounded-md bg-indigo-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-45';
const secondary = 'rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium disabled:opacity-45';

function Evidence({ evidence, attendanceLimited = false, marksLimited = false }) {
  const { attendance, marks } = evidence;
  return (
    <details className="rounded-md bg-slate-50 p-3 text-sm">
      <summary className="cursor-pointer font-medium">Evidence · {formatDateOnly(evidence.start_date)} to {formatDateOnly(evidence.end_date)}</summary>
      <div className="mt-2 space-y-3">
        {attendance && <div>
          <p><strong>Attendance {attendance.rate}%</strong> · {attendance.attended} of {attendance.recorded} counted sessions, below {attendance.threshold}%.</p>
          <p className="text-slate-600">{attendance.expected} register dates observed, {attendance.excused} excused and excluded, minimum {attendance.minimum} counted.</p>
          <ul className="mt-1 grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {attendance.records.map(row => <li key={row.id}>{formatDateOnly(row.date)} · {row.status} · <span className="text-slate-600">Register #{row.id}, updated {formatUtcTimestamp(row.updated_at)}</span></li>)}
          </ul>
        </div>}
        {marks && <div>
          <p><strong>Marks dropped {marks.drop_points} points</strong> · {marks.assessment_type}, threshold {marks.threshold} points.</p>
          <ul className="mt-1 space-y-1">
            {marks.records.map(row => <li key={row.mark_id}>{row.name} ({formatDateOnly(row.date)}) · {row.score}/{row.max_marks} · <span className="text-slate-600">Mark #{row.mark_id}, updated {formatUtcTimestamp(row.updated_at)}</span></li>)}
          </ul>
        </div>}
        {attendanceLimited && <p className="text-slate-600">Attendance coverage is insufficient for this rule.</p>}
        {marksLimited && <p className="text-slate-600">There are too few comparable recorded results for this rule.</p>}
      </div>
    </details>
  );
}

function TeacherSelect({ teachers, current = '', exclude = null }) {
  return (
    <label className="space-y-1 text-sm font-medium">Teacher
      <select name="teacher_id" className={schoolField} defaultValue={current || ''} required>
        <option value="">Choose a teacher</option>
        {teachers.filter(teacher => teacher.id !== exclude).map(teacher =>
          <option key={teacher.id} value={teacher.id}>{teacher.full_name}</option>)}
      </select>
      {!teachers.some(teacher => teacher.id !== exclude) && <span className="block text-slate-600">No eligible teacher in this section and subject.</span>}
    </label>
  );
}

function SupportEditor({ event, item, teachers, admin, today, onSave, onCancel, busy }) {
  const [outcome, setOutcome] = useState('');
  const [measure, setMeasure] = useState(item.evidence.attendance ? 'attendance' : 'marks');
  const plans = event === 'assign' || event === 'reopen';
  const checkIn = event === 'check_in';
  const reassign = event === 'reassign';
  const measured = checkIn && outcome !== 'insufficient_evidence';
  const available = [...new Map(teachers.filter(teacher => teacher.section_id === null || teacher.section_id === item.section_id)
    .map(teacher => [teacher.id, teacher])).values()];
  const marksBaseline = item.evidence.marks?.records.at(-1);
  const baseline = measure === 'attendance'
    ? `${item.evidence.attendance?.attended} / ${item.evidence.attendance?.recorded} counted sessions`
    : `${marksBaseline?.score} / ${marksBaseline?.max_marks} marks`;

  function submit(eventObject) {
    eventObject.preventDefault();
    const data = new FormData(eventObject.currentTarget);
    const teacherId = data.get('teacher_id') ? Number(data.get('teacher_id')) : null;
    const payload = { event, note: String(data.get('note') || '').trim() };
    if (plans) payload.plan = { teacher_id: teacherId, action: String(data.get('action')).trim(),
      due_date: data.get('due_date'), recheck_date: data.get('recheck_date') };
    if (reassign) payload.teacher_id = teacherId;
    if (checkIn) {
      payload.outcome = outcome;
      if (measured) Object.assign(payload, { measure, observed: Number(data.get('observed')), possible: Number(data.get('possible')) });
    }
    onSave(payload);
  }

  const noteLabel = { dismiss: 'Dismissal reason', action_taken: 'What was done?', check_in: 'What did the recheck show?',
    reopen: 'Reason for reopening', reassign: 'Reason for reassignment' }[event];

  return (
    <form onSubmit={submit} className="rounded-md border border-indigo-200 bg-indigo-50/50 p-3" aria-label="Follow-up details">
      <fieldset className="space-y-3" disabled={busy}>
        {plans && <div className="grid gap-3 sm:grid-cols-2">
          {admin && <TeacherSelect teachers={available} current={item.teacher_id} />}
          <label className="space-y-1 text-sm font-medium">Action
            <input name="action" className={schoolField} defaultValue={item.action || ''} maxLength={500} required />
          </label>
          <label className="space-y-1 text-sm font-medium">Action due
            <input name="due_date" type="date" min={today} defaultValue={today} className={schoolField} required />
          </label>
          <label className="space-y-1 text-sm font-medium">Recheck date
            <input name="recheck_date" type="date" min={today} defaultValue={today} className={schoolField} required />
          </label>
        </div>}
        {reassign && <TeacherSelect teachers={available} exclude={item.teacher_id} />}
        {checkIn && <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm font-medium">Outcome
            <select value={outcome} onChange={eventObject => setOutcome(eventObject.target.value)} className={schoolField} required>
              <option value="">Choose an outcome</option>
              {Object.entries(outcomes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {measured && <>
            <label className="space-y-1 text-sm font-medium">Measure
              <select className={schoolField} value={measure} onChange={eventObject => setMeasure(eventObject.target.value)}>
                {item.evidence.attendance && <option value="attendance">Attendance</option>}
                {item.evidence.marks && <option value="marks">Marks</option>}
              </select>
            </label>
            <label className="space-y-1 text-sm font-medium">Observed amount
              <input type="number" min="0" step="any" name="observed" className={schoolField} required />
            </label>
            <label className="space-y-1 text-sm font-medium">Possible amount
              <input type="number" min="0.01" step="any" name="possible" className={schoolField} required />
            </label>
            <p className="text-sm text-slate-700">Baseline · {baseline}. Use a comparable window or assessment.</p>
          </>}
        </div>}
        {noteLabel && <label className="block space-y-1 text-sm font-medium">{noteLabel}
          <textarea name="note" rows={2} maxLength={event === 'dismiss' ? 255 : 500} className={schoolField} required />
        </label>}
        <div className="flex flex-wrap gap-2">
          <button className={primary}>{event === 'assign' ? 'Assign follow-up' : event === 'dismiss' ? 'Confirm dismissal' : 'Save update'}</button>
          <button type="button" className={secondary} onClick={onCancel}>Cancel</button>
        </div>
      </fieldset>
    </form>
  );
}

function History({ events }) {
  return <ul className="space-y-2 rounded-md bg-slate-50 p-3 text-sm">
    {events.map((event, index) => (
      <li key={`${event.timestamp}-${index}`}>
        <strong>{eventLabels[event.action.replace('support.', '')] || event.action}</strong> · {formatUtcTimestamp(event.timestamp)}
        {event.new_values?.note && <p>{event.new_values.note}</p>}
        {event.new_values?.measure && <p>{event.new_values.measure === 'marks' ? 'Marks' : 'Attendance'} · {event.new_values.observed}/{event.new_values.possible}</p>}
        {event.new_values?.outcome && <p>{outcomes[event.new_values.outcome]}</p>}
      </li>
    ))}
  </ul>;
}

export default function StudentSupport() {
  const { isAdmin } = useAuth();
  const selection = useAcademicSelection();
  const [rules, setRules] = useState(defaultRules);
  const [screen, setScreen] = useState(null);
  const [editor, setEditor] = useState(null);
  const [history, setHistory] = useState(null);
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  function clearReview() {
    setScreen(null);
    setHistory(null);
    setEditor(null);
    setMessage('');
    setError('');
  }

  async function load(context, query) {
    const [queue, cases, teachers] = await Promise.all([
      studentSupportApi.review(query), studentSupportApi.cases(context),
      isAdmin ? studentSupportApi.assignees(context) : Promise.resolve([]),
    ]);
    setScreen({ context, query, queue, cases, teachers });
  }

  async function run(label, request) {
    setError('');
    setBusy(label);
    try { await request(); }
    catch (err) { setError(extractApiError(err)); }
    finally { setBusy(''); }
  }

  function review(event) {
    event.preventDefault();
    clearReview();
    const { session_id, class_id, subject_id, section_id } = selection.context;
    const context = { session_id, class_id, subject_id, section_id };
    const query = { ...context, ...rules, as_of: rules.as_of || null };
    return run('Loading the review…', () => load(context, query));
  }

  function save(item, payload, isDecision) {
    return run('Saving the follow-up…', async () => {
      if (isDecision) {
        await studentSupportApi.decide({ query: screen.query, student_id: item.student_id, signal_key: item.signal_key,
          expected_version: item.case_version, decision: payload.event, plan: payload.plan, reason: payload.note || null });
      } else {
        await studentSupportApi.update(item.id, { ...payload, expected_version: item.version });
      }
      setEditor(null);
      setHistory(null);
      setMessage('Update saved.');
      await load(screen.context, screen.query);
    });
  }

  function readHistory(id) {
    if (history?.id === id) { setHistory(null); return; }
    return run('Loading history…', async () => setHistory({ id, events: await studentSupportApi.history(id) }));
  }

  function openEditor(target, id, event) {
    setMessage('');
    setError('');
    setEditor({ target, id, event });
  }

  const today = screen?.queue.today || getLocalDateString();
  const cases = screen?.cases.filter(item => filter === 'all' || (filter === 'overdue' ? item.overdue : item.status === filter)) || [];

  return (
    <div className="space-y-6">
      <header><h1 className="text-2xl font-semibold">Student support</h1>
        <p className="mt-1 text-sm text-slate-600">Review attendance and marks, assign a follow-up, and record what the recheck shows.</p></header>
      {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {(busy || message) && <p role="status" className="text-sm text-slate-700">{busy || message}</p>}
      <form onSubmit={review} className="rounded-xl border bg-white p-4 sm:p-6">
        <fieldset className="space-y-4" disabled={Boolean(busy)}>
          <AcademicSelection selection={{ ...selection, choose: event => { selection.choose(event); clearReview(); } }} />
          <details>
            <summary className="cursor-pointer text-sm font-semibold">Review dates and thresholds</summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <label className="space-y-1 text-sm font-medium">Review end date
                <input type="date" max={today} value={rules.as_of} className={schoolField} onChange={event => {
                  setRules(current => ({ ...current, as_of: event.target.value })); clearReview();
                }} />
              </label>
              {rulesFields.map(([key, label, min, max]) => <label key={key} className="space-y-1 text-sm font-medium">{label}
                <input type="number" min={min} max={max} required value={rules[key]} className={schoolField} onChange={event => {
                  setRules(current => ({ ...current, [key]: event.target.value })); clearReview();
                }} />
              </label>)}
            </div>
          </details>
          <button className={primary} disabled={!selection.context.class_id || !selection.context.subject_id}>Load review</button>
        </fieldset>
      </form>

      {screen && <>
        <section className="space-y-4 rounded-xl border bg-white p-4 sm:p-6" aria-labelledby="review-title">
          <div>
            <h2 id="review-title" className="text-lg font-semibold">Review queue</h2>
            <p className="mt-1 text-sm text-slate-600">{screen.queue.students_reviewed} students reviewed · {formatDateOnly(screen.queue.start_date)}–{formatDateOnly(screen.queue.end_date)}</p>
            <p className="text-sm text-slate-600">Coverage limits · {screen.queue.limited_attendance} with insufficient attendance, {screen.queue.limited_marks} with insufficient comparable marks.</p>
          </div>
          <p className="text-sm text-slate-600">Attendance uses dates observed in the section register. A missing record on those dates limits the evidence. Marks compare two recorded results of the same exam type.</p>
          {screen.queue.items.length ? <ul className="space-y-3">
            {screen.queue.items.map(item => <li key={item.student_id} className="space-y-2 rounded-lg border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div><h3 className="font-semibold">{item.student_name}</h3>
                  <p className="text-sm text-slate-600">{item.admission_number} · {item.case_status ? statuses[item.case_status] : 'Needs review'}</p></div>
                {item.actionable && <div className="flex gap-2">
                  <button className={primary} disabled={Boolean(busy)} onClick={() => openEditor('review', item.student_id, 'assign')}>{isAdmin ? 'Assign' : 'Assign to me'}</button>
                  <button className={secondary} disabled={Boolean(busy)} onClick={() => openEditor('review', item.student_id, 'dismiss')}>Dismiss</button>
                </div>}
              </div>
              <p className="text-sm">{[item.evidence.attendance && 'Attendance below threshold', item.evidence.marks && 'Declining marks'].filter(Boolean).join(' · ')}</p>
              <Evidence evidence={item.evidence} attendanceLimited={item.attendance_limited} marksLimited={item.marks_limited} />
              {editor?.target === 'review' && editor.id === item.student_id && (
                <SupportEditor key={editor.event} event={editor.event} item={item} teachers={screen.teachers} admin={isAdmin} today={today}
                  busy={Boolean(busy)} onCancel={() => setEditor(null)} onSave={payload => save(item, payload, true)} />
              )}
            </li>)}
          </ul> : <p className="text-sm text-slate-600">No review flags for this selection.</p>}
        </section>

        <section className="space-y-4 rounded-xl border bg-white p-4 sm:p-6" aria-labelledby="follow-ups-title">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div><h2 id="follow-ups-title" className="text-lg font-semibold">{isAdmin ? 'Follow-ups' : 'My follow-ups'}</h2>
              <p className="text-sm text-slate-600">{screen.cases.filter(item => item.overdue).length} overdue · {screen.cases.filter(item => item.status === 'checked').length} checked</p></div>
            <label className="space-y-1 text-sm font-medium">Filter
              <select className={schoolField} value={filter} onChange={event => { setFilter(event.target.value); setEditor(null); setHistory(null); }}>
                <option value="all">All follow-ups</option><option value="overdue">Overdue</option>
                {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
          </div>
          {cases.length ? <ul className="space-y-3">{cases.map(item => <li key={item.id} className="space-y-2 rounded-lg border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div><h3 className="font-semibold">{item.student_name}</h3>
                <p className="text-sm text-slate-600">{item.admission_number} · {statuses[item.status]}{item.teacher_name && ` · ${item.teacher_name}`}</p></div>
              {item.overdue && <span className="rounded bg-amber-100 px-2 py-1 text-sm font-medium text-amber-900">Overdue</span>}
            </div>
            {item.action && <p className="text-sm">{item.action}</p>}
            {item.due_date && <p className="text-sm text-slate-600">Due {formatDateOnly(item.due_date)} · Recheck {formatDateOnly(item.recheck_date)}</p>}
            {item.outcome && <p className="text-sm font-medium">{outcomes[item.outcome]}</p>}
            <Evidence evidence={item.evidence} />
            <div className="flex flex-wrap gap-2">
              {item.status === 'assigned' && <button className={primary} disabled={Boolean(busy)} onClick={() => openEditor('case', item.id, 'action_taken')}>Record action</button>}
              {item.status === 'action_taken' && <button className={primary} disabled={Boolean(busy)} onClick={() => openEditor('case', item.id, 'check_in')}>Record check-in</button>}
              {['checked', 'dismissed'].includes(item.status) && <button className={secondary} disabled={Boolean(busy)} onClick={() => openEditor('case', item.id, 'reopen')}>Reopen</button>}
              {isAdmin && ['assigned', 'action_taken'].includes(item.status) && <button className={secondary} disabled={Boolean(busy)} onClick={() => openEditor('case', item.id, 'reassign')}>Reassign</button>}
              <button className={secondary} disabled={Boolean(busy)} onClick={() => readHistory(item.id)}>{history?.id === item.id ? 'Hide history' : 'View history'}</button>
            </div>
            {history?.id === item.id && <History events={history.events} />}
            {editor?.target === 'case' && editor.id === item.id && (
              <SupportEditor key={editor.event} event={editor.event} item={item} teachers={screen.teachers} admin={isAdmin} today={today}
                busy={Boolean(busy)} onCancel={() => setEditor(null)} onSave={payload => save(item, payload, false)} />
            )}
          </li>)}</ul> : <p className="text-sm text-slate-600">No follow-ups match this selection.</p>}
        </section>
      </>}
    </div>
  );
}
