import React from 'react';
import { formatDateOnly, formatUtcTimestamp } from '../utils/format';

export default function ReviewEvidence({ evidence, attendanceLimited = false, marksLimited = false }) {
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
