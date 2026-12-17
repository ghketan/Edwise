import React, { useState } from 'react';
import { academicsApi } from '../../api/academics';

function describe(row, attendance) {
  if (!row) return 'No record';
  const value = attendance ? row.status : row.is_absent ? 'Absent' : row.score ?? 'Blank';
  const note = attendance ? row.notes : row.remarks;
  return [value, note].filter(v => v != null && v !== '').join(' · ');
}

// Read a separate snapshot. Comparing must never advance the editor's expected versions.
export default function ConflictComparison({ conflict, students, subjects = [] }) {
  const [rows, setRows] = useState(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const attendance = !!conflict.params;
  const compare = async () => {
    setLoading(true);
    setFailed(false);
    try {
      const records = attendance
        ? await academicsApi.getAttendance(conflict.params)
        : await academicsApi.getMarksForExam(conflict.exam_id);
      if (!Array.isArray(records)) throw new Error('Invalid response');
      const drafts = new Map(conflict.entries?.map(e => [e.student_id, e]));
      const names = new Map(students.map(s => [s.id, s.full_name]));
      const latest = new Map(records.map(r => [r.student_id + '/' + (attendance ? r.subject_id : ''), r]));
      const results = [];
      for (const [id, name] of names) {
        if (conflict.entries && !drafts.has(id)) continue;
        for (const subject of attendance ? subjects : [null]) {
          if (conflict.params?.subject_id && subject.id !== conflict.params.subject_id) continue;
          const row = latest.get(id + '/' + (subject?.id ?? ''));
          if (!row && !drafts.has(id)) continue;
          results.push({
            name: subject ? name + ' · ' + subject.name : name,
            draft: conflict.entries ? describe(drafts.get(id), attendance) : 'See CSV',
            saved: describe(row, attendance) + ' (v' + (row?.version ?? 0) + ')',
          });
        }
      }
      setRows(results);
    } catch {
      setFailed(true);
      setRows(null);
    } finally {
      setLoading(false);
    }
  };
  return (
    <section className="rounded-lg border border-amber-300 bg-white p-3 text-xs">
      <button className="font-semibold underline" type="button" disabled={loading} onClick={compare}>
        {loading ? 'Reading records…' : 'Compare with saved records'}
      </button>
      {failed && <p role="alert">Could not load the latest records. Your edits are still here.</p>}
      {rows && <div className="mt-2 max-h-60 overflow-auto">
        <p>Review the differences before reloading. Reapply any corrections after reload.</p>
        <table className="mt-2 w-full text-left">
          <thead><tr><th>Student</th><th>Your submission</th><th>Saved record</th></tr></thead>
          <tbody>{rows.map((r, i) => <tr className="border-t" key={i}>
            <td>{r.name}</td><td>{r.draft}</td><td>{r.saved}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>
  );
}
