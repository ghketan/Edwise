import React, { useEffect, useState } from 'react';
import { academicsApi } from '../api/academics';
import { institutionApi } from '../api/institution';
import { studentSupportApi } from '../api/studentSupport';
import { useAuth } from '../context/AuthContext';
import { extractApiError } from '../utils/format';

export const schoolField = 'w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';

export function useAcademicSelection({ includeExams = false, includeSubjects = true } = {}) {
  const { isTeacher, isCoordinator, teacherId } = useAuth();
  const [context, setContext] = useState({ session_id: null, class_id: null, section_id: null, subject_id: null, exam_id: null });
  const [sessions, setSessions] = useState([]);
  const [sessionData, setSessionData] = useState({});
  const [classData, setClassData] = useState({});
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    institutionApi.getSessions().then(items => {
      if (!active) return;
      setSessions(items);
      const preferred = items.find(item => item.is_active) || items[0];
      if (preferred) setContext(current => ({ ...current, session_id: preferred.id }));
    }).catch(err => { if (active) setError(extractApiError(err)); });
    return () => { active = false; };
  }, []);

  const { session_id: sessionId, class_id: classId, section_id: sectionId } = context;
  useEffect(() => {
    if (!sessionId || (isTeacher && !teacherId)) return;
    let active = true;
    Promise.all([
      isCoordinator ? studentSupportApi.coordinationOptions(sessionId) : institutionApi.getClasses(sessionId),
      isTeacher ? institutionApi.getTeacherAssignments(teacherId, sessionId) : Promise.resolve([]),
    ]).then(([classes, assignments]) => {
      if (active) setSessionData({ sessionId, classes, assignments });
    }).catch(err => { if (active) setError(extractApiError(err)); });
    return () => { active = false; };
  }, [sessionId, isTeacher, teacherId, isCoordinator]);

  useEffect(() => {
    if (!sessionId || !classId || isCoordinator) return;
    let active = true;
    Promise.all([
      institutionApi.getSections(classId), includeSubjects ? institutionApi.getClassSubjects(classId) : Promise.resolve([]),
      includeExams ? academicsApi.getExams({ session_id: sessionId, class_id: classId }) : Promise.resolve([]),
    ]).then(([sections, subjects, exams]) => {
      if (active) setClassData({ classId, sections, subjects, exams });
    }).catch(err => { if (active) setError(extractApiError(err)); });
    return () => { active = false; };
  }, [sessionId, classId, includeExams, includeSubjects, isCoordinator]);

  function choose(event) {
    const { name, value } = event.target;
    setError('');
    setContext(current => {
      const next = { ...current, [name]: value ? Number(value) : null };
      if (name === 'session_id') next.class_id = null;
      if (name === 'session_id' || name === 'class_id') next.section_id = null;
      if (['session_id', 'class_id', 'section_id'].includes(name)) {
        next.subject_id = null;
        next.exam_id = null;
      }
      return next;
    });
  }

  const currentSession = sessionData.sessionId === sessionId ? sessionData : {};
  const currentClass = isCoordinator ? (currentSession.classes?.find(item => item.id === classId) || {})
    : classData.classId === classId ? classData : {};
  const assignments = (currentSession.assignments || []).filter(item => item.class_id === classId);
  const classes = (currentSession.classes || []).filter(item => !isTeacher ||
    currentSession.assignments.some(assignment => assignment.class_id === item.id));
  const sections = (currentClass.sections || []).filter(item => !isTeacher ||
    assignments.some(assignment => assignment.section_id === null || assignment.section_id === item.id));
  const subjects = (currentClass.subjects || []).filter(item => !isTeacher ||
    assignments.some(assignment => assignment.subject_id === item.id &&
      (!sectionId || assignment.section_id === null || assignment.section_id === sectionId)));
  const exams = (currentClass.exams || []).filter(exam => !sectionId || !exam.section_id || exam.section_id === sectionId);

  const scoped = isTeacher || isCoordinator;
  const noAssignments = scoped && currentSession.classes && classes.length === 0;
  return { context, choose, sessions, classes, sections, subjects, exams, error, scoped, noAssignments };
}

function SchoolSelect({ label, name, value, options, placeholder, onChange, required = false, disabled = false }) {
  return (
    <label className="min-w-0 space-y-1 text-sm font-medium">
      <span>{label}</span>
      <select name={name} value={value ?? ''} onChange={onChange} required={required} disabled={disabled} className={schoolField}>
        <option value="">{placeholder}</option>
        {options.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
      </select>
    </label>
  );
}

export default function AcademicSelection({ selection, assessment = false, scopeOnly = false }) {
  const { context, choose, sessions, classes, sections, subjects, exams, error, scoped, noAssignments } = selection;
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <SchoolSelect label="Academic session" name="session_id" value={context.session_id} options={sessions}
          placeholder="Choose a session" onChange={choose} required />
        <SchoolSelect label="Class" name="class_id" value={context.class_id} options={classes}
          placeholder="Choose a class" onChange={choose} required disabled={!context.session_id} />
        <SchoolSelect label="Section" name="section_id" value={context.section_id} options={sections}
          placeholder={scoped ? 'My assigned sections' : 'All sections'} onChange={choose} disabled={!context.class_id} />
        {!scopeOnly && (assessment ? (
          <SchoolSelect label="Exam" name="exam_id" value={context.exam_id}
            options={exams.map(exam => ({ ...exam, name: `${exam.name} (${exam.subject_name || 'Subject'} · ${exam.date})` }))}
            placeholder="Choose an exam" onChange={choose} required disabled={!context.class_id} />
        ) : (
          <SchoolSelect label="Subject" name="subject_id" value={context.subject_id} options={subjects}
            placeholder="Choose a subject" onChange={choose} required disabled={!context.class_id} />
        ))}
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {noAssignments && <p className="text-sm text-slate-600">You have no class assignments in this session.</p>}
    </>
  );
}
