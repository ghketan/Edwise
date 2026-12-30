import React, { useEffect, useState } from 'react';
import AcademicSelection, { schoolField, useAcademicSelection } from '../../components/AcademicSelection';
import { schoolImportsApi } from '../../api/studentSupport';
import { extractApiError, formatDateOnly, formatUtcTimestamp, uploadSizeError } from '../../utils/format';

const fieldsByKind = {
  attendance: [
    ['student', 'Admission number', true, ['admission number', 'admission no', 'admission id', 'adm no']],
    ['date', 'Attendance date', true, ['date', 'attendance date']],
    ['status', 'Attendance status', true, ['status', 'attendance status', 'attendance']],
    ['notes', 'Notes', false, ['notes', 'remarks']],
  ],
  marks: [
    ['student', 'Admission number', true, ['admission number', 'admission no', 'admission id', 'adm no']],
    ['score', 'Score', true, ['score', 'marks', 'marks obtained']],
    ['absent', 'Absence', false, ['absent', 'is absent']],
    ['notes', 'Remarks', false, ['remarks', 'notes']],
  ],
};
const countLabels = { add: 'Added', update: 'Updated', unchanged: 'Unchanged', skipped: 'Skipped', error: 'Errors' };
const normalize = value => value.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
const button = 'rounded-md bg-indigo-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-45';

function suggestedMapping(kind, headers) {
  return Object.fromEntries(fieldsByKind[kind].map(([key, , , aliases]) => [
    key, headers.find(header => aliases.includes(normalize(header))) || '',
  ]));
}

function Counts({ counts }) {
  return (
    <dl className="flex flex-wrap gap-3 text-sm">
      {Object.entries(countLabels).map(([key, label]) => (
        <div key={key} className="rounded-md bg-slate-100 px-3 py-1.5">
          <dt className="text-slate-600">{label}</dt>
          <dd className="font-semibold tabular-nums">{counts[key]}</dd>
        </div>
      ))}
    </dl>
  );
}

function showValues(values) {
  if (!values) return '—';
  const result = values.status ?? (values.is_absent ? 'Absent' : (values.score ?? 'Blank'));
  const note = values.notes ?? values.remarks;
  return note ? `${result} · ${note}` : result;
}

export default function SchoolImports() {
  const selection = useAcademicSelection({ includeExams: true });
  const { context } = selection;
  const [kind, setKind] = useState('attendance');
  const [profiles, setProfiles] = useState([]);
  const [profileId, setProfileId] = useState(null);
  const [name, setName] = useState('');
  const [file, setFile] = useState(null);
  const [headers, setHeaders] = useState([]);
  const [mapping, setMapping] = useState({});
  const [dateFormat, setDateFormat] = useState('YYYY-MM-DD');
  const [reason, setReason] = useState('School file import');
  const [preview, setPreview] = useState(null);
  const [applied, setApplied] = useState(null);
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [history, setHistory] = useState([]);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    schoolImportsApi.profiles().then(items => { if (active) setProfiles(items); })
      .catch(err => { if (active) setError(extractApiError(err)); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setHistory([]);
    if (context.class_id) {
      schoolImportsApi.history(context.class_id).then(items => { if (active) setHistory(items); })
        .catch(err => { if (active) setError(extractApiError(err)); });
    }
    return () => { active = false; };
  }, [context.class_id]);

  const fields = fieldsByKind[kind];
  const saved = profiles.find(profile => profile.id === profileId);
  const columns = saved?.column_map || mapping;
  const mappingValid = fields.every(([key, , required]) => (!required && !columns[key]) || headers.includes(columns[key]));
  const selectedTarget = kind === 'attendance' ? context.subject_id : context.exam_id;
  const inputMapping = { kind, column_map: columns, date_format: saved?.date_format || dateFormat };
  const changedCount = applied ? applied.counts.add + applied.counts.update : 0;
  const config = {
    target: { ...context, subject_id: kind === 'attendance' ? context.subject_id : null,
      exam_id: kind === 'marks' ? context.exam_id : null },
    ...(profileId ? { profile_id: profileId } : { mapping: inputMapping }),
  };

  function resetPreview() {
    setPreview(null);
    setApplied(null);
    setErrorsOnly(false);
    setError('');
  }

  async function run(label, request) {
    setError('');
    setBusy(label);
    try {
      await request();
    } catch (err) {
      setError(extractApiError(err));
    } finally {
      setBusy('');
    }
  }

  async function chooseFile(event) {
    const chosen = event.target.files?.[0];
    resetPreview();
    setFile(null);
    setHeaders([]);
    if (!chosen) return;
    const sizeError = uploadSizeError(chosen, 2);
    if (sizeError) { setError(sizeError); return; }
    await run('Reading the header row…', async () => {
      const found = (await schoolImportsApi.headers(chosen)).filter(Boolean);
      setFile(chosen);
      setHeaders(found);
      setMapping(suggestedMapping(kind, found));
    });
  }

  function saveMapping() {
    return run('Saving mapping…', async () => {
      const result = await schoolImportsApi.saveProfile({ ...inputMapping, name: name.trim() });
      setProfiles(current => [...current, result].sort((a, b) => a.name.localeCompare(b.name)));
      setProfileId(result.id);
      setName('');
    });
  }

  function previewFile(event) {
    event.preventDefault();
    resetPreview();
    return run('Checking rows…', async () => {
      const result = await schoolImportsApi.preview(file, config);
      setPreview(result);
      setErrorsOnly(result.counts.error > 0);
    });
  }

  function applyFile() {
    return run('Applying import…', async () => {
      const result = await schoolImportsApi.apply(file, config, preview.confirmation, reason.trim());
      setApplied(result);
      setHistory(items => [result, ...items.filter(item => item.id !== result.id)].slice(0, 20));
    });
  }

  return (
    <div className="space-y-6">
      <header><h1 className="text-2xl font-semibold">School imports</h1>
        <p className="mt-1 text-sm text-slate-600">Bring attendance or marks into Edwise from an ERP export or a spreadsheet.</p></header>
      {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {busy && <p role="status" className="text-sm text-slate-600">{busy}</p>}
      <form onSubmit={previewFile} className="rounded-xl border bg-white p-4 sm:p-6">
        <fieldset disabled={Boolean(busy)} className="space-y-4">
          <label className="block max-w-xs space-y-1 text-sm font-medium">Records to import
            <select value={kind} onChange={event => {
              setKind(event.target.value); setProfileId(null); setMapping(suggestedMapping(event.target.value, headers)); resetPreview();
            }} className={schoolField}>
              <option value="attendance">Attendance</option><option value="marks">Exam marks</option>
            </select>
          </label>
          <AcademicSelection selection={{ ...selection, choose: event => { selection.choose(event); resetPreview(); } }}
            assessment={kind === 'marks'} />
          <label className="block space-y-1 text-sm font-medium">Source file
            <input type="file" accept=".csv,.xlsx" onChange={chooseFile} className={schoolField} />
          </label>
          <p className="text-sm text-slate-600">Use UTF-8 CSV or the first worksheet of an XLSX file. Map the school admission number exactly, including leading zeros.</p>
          {file && <>
            <label className="block max-w-sm space-y-1 text-sm font-medium">Column mapping
              <select className={schoolField} value={profileId ?? ''} onChange={event => {
                setProfileId(event.target.value ? Number(event.target.value) : null); resetPreview();
              }}>
                <option value="">Map the columns in this file</option>
                {profiles.filter(item => item.kind === kind).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {fields.map(([key, label, required]) => (
                <label key={key} className="min-w-0 space-y-1 text-sm font-medium">{label}{!required && ' (optional)'}
                  <select className={schoolField} value={columns[key] || ''} disabled={Boolean(saved)} onChange={event => {
                    setMapping(current => ({ ...current, [key]: event.target.value })); resetPreview();
                  }}>
                    <option value="">{required ? 'Choose a column' : 'Leave existing values'}</option>
                    {columns[key] && !headers.includes(columns[key]) && <option value={columns[key]}>{columns[key]} (missing)</option>}
                    {headers.map(header => <option key={header} value={header}>{header}</option>)}
                  </select>
                </label>
              ))}
              {kind === 'attendance' && <label className="space-y-1 text-sm font-medium">Text date format
                <select className={schoolField} value={saved?.date_format || dateFormat} disabled={Boolean(saved)} onChange={event => {
                  setDateFormat(event.target.value); resetPreview();
                }}>
                  {['YYYY-MM-DD', 'DD/MM/YYYY', 'DD-MM-YYYY'].map(format => <option key={format}>{format}</option>)}
                </select>
              </label>}
            </div>
            <p className="text-sm text-slate-600">{kind === 'attendance'
              ? 'Attendance accepts present, absent, late and excused, or P, A, L and E.'
              : 'A blank score is skipped. Zero is a score. Use AB in the score column or yes in the absence column for an absence.'}</p>
            {!saved && <div className="flex flex-wrap items-end gap-2">
              <label className="space-y-1 text-sm font-medium">Save mapping as
                <input className={schoolField} value={name} maxLength={100} onChange={event => setName(event.target.value)} />
              </label>
              <button type="button" className="rounded-md border px-3 py-2 text-sm disabled:opacity-45"
                onClick={() => { resetPreview(); saveMapping(); }} disabled={!name.trim() || !mappingValid}>Save mapping</button>
            </div>}
            <button className={button} disabled={!context.session_id || !context.class_id || !selectedTarget || !mappingValid}>Preview rows</button>
          </>}
        </fieldset>
      </form>

      {preview && <section className="space-y-4 rounded-xl border bg-white p-4 sm:p-6">
        <h2 className="text-lg font-semibold">Import preview</h2>
        <Counts counts={preview.counts} />
        {preview.counts.error > 0 && <p className="text-sm text-red-700">Correct the rows below and upload the file again. The batch applies after every row passes validation.</p>}
        {preview.counts.error > 0 && <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={errorsOnly} onChange={event => setErrorsOnly(event.target.checked)} /> Show errors only
        </label>}
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 bg-slate-100"><tr>{['Row', 'Admission number', 'Date', 'Result', 'Existing', 'Proposed'].map(label =>
              <th className="p-2" key={label} scope="col">{label}</th>)}</tr></thead>
            <tbody>{preview.rows.filter(row => !errorsOnly || row.state === 'error').map(row => (
              <tr key={row.line} className="border-b align-top">
                <td className="p-2">{row.line}</td><td className="p-2">{row.admission_number || '—'}</td>
                <td className="whitespace-nowrap p-2">{formatDateOnly(row.date)}</td>
                <td className={`p-2 ${row.state === 'error' ? 'font-medium text-red-700' : ''}`}>{row.detail}</td>
                <td className="p-2">{showValues(row.before)}</td><td className="p-2">{showValues(row.after)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        {applied ? <p role="status" className="text-sm font-medium text-emerald-800">Import #{applied.id} recorded. {changedCount} {changedCount === 1 ? 'record' : 'records'} changed.</p>
          : preview.confirmation && <div className="flex flex-wrap items-end gap-2">
            <label className="space-y-1 text-sm font-medium">Audit reason
              <input className={schoolField} maxLength={255} value={reason} onChange={event => setReason(event.target.value)} />
            </label>
            <button type="button" className={button} disabled={Boolean(busy) || reason.trim().length < 5} onClick={applyFile}>Apply import</button>
          </div>}
      </section>}

      {context.class_id && <section className="space-y-3 rounded-xl border bg-white p-4 sm:p-6">
        <h2 className="text-lg font-semibold">Import history</h2>
        {history.length ? <ul className="divide-y text-sm">
          {history.map(item => <li key={item.id} className="py-2">
            <span className="font-medium">{item.source_name}</span> · {item.kind} · {formatUtcTimestamp(item.created_at)}
            <p className="text-slate-600">{item.counts.add} added, {item.counts.update} updated, {item.counts.unchanged} unchanged, {item.counts.skipped} skipped</p>
          </li>)}
        </ul> : <p className="text-sm text-slate-600">Applied imports for this class will appear here.</p>}
      </section>}
    </div>
  );
}
