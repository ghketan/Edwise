import api from './client';

function sendFile(path, file, fields = {}) {
  const form = new FormData();
  form.append('file', file);
  for (const [key, value] of Object.entries(fields)) form.append(key, value);
  return api.post(path, form, { timeout: 60000, headers: { 'Content-Type': 'multipart/form-data' } }).then(res => res.data);
}

export const schoolImportsApi = {
  profiles: () => api.get('/school-imports/profiles').then(res => res.data),
  saveProfile: payload => api.post('/school-imports/profiles', payload).then(res => res.data),
  headers: file => sendFile('/school-imports/headers', file),
  preview: (file, config) => sendFile('/school-imports/preview', file, { config: JSON.stringify(config) }),
  apply: (file, config, confirmation, reason) => sendFile('/school-imports/apply', file, {
    config: JSON.stringify(config), confirmation, reason,
  }),
  history: classId => api.get(`/school-imports/history/${classId}`).then(res => res.data),
};

export const studentSupportApi = {
  coordinationOptions: sessionId => api.get('/student-support/coordination-options', {
    params: { session_id: sessionId },
  }).then(res => res.data),
  weeklyReview: params => api.get('/student-support/weekly-review', { params }).then(res => res.data),
  review: params => api.get('/student-support/review', { params }).then(res => res.data),
  assignees: params => api.get('/student-support/assignees', { params }).then(res => res.data),
  cases: params => api.get('/student-support/follow-ups', { params }).then(res => res.data),
  decide: payload => api.post('/student-support/decisions', payload).then(res => res.data),
  history: id => api.get(`/student-support/follow-ups/${id}/history`).then(res => res.data),
  update: (id, payload) => api.patch(`/student-support/follow-ups/${id}`, payload).then(res => res.data),
};
