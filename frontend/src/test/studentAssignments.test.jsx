import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { academicsApi } from '../api/academics';
import StudentAssignments from '../pages/student/StudentAssignments';

const state = vi.hoisted(() => ({ sessionId: 1 }));
vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({
    studentId: 1,
    studentProfile: { class_id: 3 },
    activeSession: { id: state.sessionId },
  }),
}));
vi.mock('../api/academics', () => ({
  academicsApi: {
    getAssignments: vi.fn(),
    getSubmissions: vi.fn(),
  },
}));

afterEach(() => {
  state.sessionId = 1;
  vi.resetAllMocks();
  vi.restoreAllMocks();
});

it('cancels a stale coursework load when the academic session changes', async () => {
  let resolveOld;
  const oldRequest = new Promise(resolve => { resolveOld = resolve; });
  academicsApi.getAssignments.mockReturnValueOnce(oldRequest).mockResolvedValueOnce([]);
  const { rerender } = render(<StudentAssignments />);
  const [, { signal }] = academicsApi.getAssignments.mock.calls[0];

  state.sessionId = 2;
  rerender(<StudentAssignments />);
  expect(signal.aborted).toBe(true);
  expect(await screen.findByText('No assignments assigned.')).toBeVisible();
  await act(async () => resolveOld([{ id: 1, title: 'Old coursework' }]));
  expect(academicsApi.getSubmissions).not.toHaveBeenCalled();
  expect(screen.queryByText('Old coursework')).not.toBeInTheDocument();
});

it('does not report a sign-out cancellation as a coursework failure', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => {});
  academicsApi.getAssignments.mockRejectedValueOnce(Object.assign(new Error('canceled'), {
    code: 'ERR_CANCELED',
  }));
  render(<StudentAssignments />);
  await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(error).not.toHaveBeenCalled();
});

it('shows an error if the coursework request fails', async () => {
  academicsApi.getAssignments.mockRejectedValueOnce(new Error('Offline'));
  render(<StudentAssignments />);
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByText('No assignments assigned.')).not.toBeInTheDocument();
});
