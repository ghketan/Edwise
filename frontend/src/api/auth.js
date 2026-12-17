import axios from 'axios';
import api, { LOGOUT_TIMEOUT_MS } from './client';

export const authApi = {
  login: async (username, password, otp) => {
    const res = await api.post('/auth/login', { username, password, otp: otp || undefined });
    return res.data;
  },
  registerStudent: async (data) => {
    // API-002: requires the one-time claim code issued by the school (admission_number, class_id, claim_code, password)
    const res = await api.post('/auth/register-student', data);
    return res.data;
  },
  getMe: async (config = {}) => {
    const res = await api.get('/auth/me', config);
    return res.data;
  },
  logout: async (config = {}) => {
    // Revokes every outstanding token of this user on the server with a bounded deadline.
    const res = await api.post('/auth/logout', null, {
      timeout: LOGOUT_TIMEOUT_MS,
      ...config,
    });
    return res.data;
  },
  logoutWithToken: async (accessToken, timeoutMs = LOGOUT_TIMEOUT_MS) => {
    if (!accessToken) return null;
    // Direct bounded revocation using captured outgoing credentials after local state is already cleared.
    const res = await axios.post(`${api.defaults.baseURL}/auth/logout`, null, {
      timeout: timeoutMs,
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${accessToken}`,
      },
    });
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
