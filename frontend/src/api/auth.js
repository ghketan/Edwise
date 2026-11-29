import api from './client';

export const authApi = {
  login: async (username, password) => {
    const res = await api.post('/auth/login', { username, password });
    return res.data;
  },
  registerStudent: async (data) => {
    // API-002: requires the one-time claim code issued by the school (admission_number, class_id, claim_code, password)
    const res = await api.post('/auth/register-student', data);
    return res.data;
  },
  getMe: async () => {
    const res = await api.get('/auth/me');
    return res.data;
  },
  logout: async () => {
    // Revokes every outstanding token of this user on the server.
    const res = await api.post('/auth/logout');
    return res.data;
  },
  changePassword: async (currentPassword, newPassword) => {
    const res = await api.post('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    });
    return res.data; // fresh token pair for the current session
  },
};
