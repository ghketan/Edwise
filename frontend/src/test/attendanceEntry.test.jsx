import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import AttendanceEntry from '../pages/teacher/AttendanceEntry';
import { institutionApi } from '../api/institution';
import { academicsApi } from '../api/academics';

let mockAuthState;

vi.mock('../context/AuthContext', () => ({
  useAuth: () => mockAuthState,
}));

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('AttendanceEntry race-condition safety and session gating', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockAuthState = {
      teacherProfile: { id: 10 },
      teacherId: 10,
      activeSession: { id: 5, name: '2026-2027', is_active: true },
      sessionStatus: 'ready',
      isAdmin: false,
    };
  });

  it('Item 03: two dates returned in reverse order keep the currently selected date and disable save until loaded', async () => {
    const date1Deferred = createDeferred();
    const date2Deferred = createDeferred();

    vi.spyOn(institutionApi, 'getTeacherAssignments').mockResolvedValue([
      { class_id: 1, subject_id: 1, section_id: 1 },
    ]);
    vi.spyOn(institutionApi, 'getClassSubjects').mockResolvedValue([{ id: 1, name: 'Math', code: 'M101' }]);
    vi.spyOn(institutionApi, 'getStudents').mockResolvedValue([
      { id: 101, full_name: 'Alice', admission_number: 'STU001', roll_number: '1' },
    ]);

    const signals = [];
    vi.spyOn(academicsApi, 'getAttendance').mockImplementation((params, config) => {
      signals.push(config?.signal);
      if (params.date === '2026-12-16') return date2Deferred.promise;
      return date1Deferred.promise;
    });

    render(<AttendanceEntry />);

    // Wait for initial load for today's date to begin
    await waitFor(() => expect(academicsApi.getAttendance).toHaveBeenCalledTimes(1));

    const saveBtn = screen.getByRole('button', { name: /save attendance/i });
    expect(saveBtn).toBeDisabled();

    // Switch date to 2026-12-16 BEFORE the first date's response returns
    const dateInput = document.querySelector('input[type="date"]');
    fireEvent.change(dateInput, { target: { value: '2026-12-16' } });

    await waitFor(() => expect(academicsApi.getAttendance).toHaveBeenCalledTimes(2));
    // First load's AbortController must have been aborted
    expect(signals[0]?.aborted).toBe(true);

    // Date 2 resolves FIRST with Alice = 'absent'
    await act(async () => {
      date2Deferred.resolve([{ student_id: 101, status: 'absent', notes: 'Sick on Dec 16' }]);
    });

    await waitFor(() => expect(saveBtn).not.toBeDisabled());
    expect(screen.getByDisplayValue('Sick on Dec 16')).toBeInTheDocument();

    // Date 1 resolves LATER with Alice = 'present' — MUST be ignored
    await act(async () => {
      date1Deferred.resolve([{ student_id: 101, status: 'present', notes: 'Stale earlier date note' }]);
      await Promise.resolve();
    });

    expect(screen.getByDisplayValue('Sick on Dec 16')).toBeInTheDocument();
    expect(screen.queryByDisplayValue('Stale earlier date note')).not.toBeInTheDocument();
  });

  it('Item 04: missing activeSession disables saving and never requests session_id=1', async () => {
    mockAuthState = {
      ...mockAuthState,
      activeSession: null,
      sessionStatus: 'inactive_only',
    };

    const getAttSpy = vi.spyOn(academicsApi, 'getAttendance').mockResolvedValue([]);
    const saveAttSpy = vi.spyOn(academicsApi, 'saveAttendance').mockResolvedValue({ saved_count: 1 });
    const getAssignSpy = vi.spyOn(institutionApi, 'getTeacherAssignments').mockResolvedValue([]);

    render(<AttendanceEntry />);

    expect(screen.getByText(/no active academic session/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /save attendance/i })).toBeDisabled();
    expect(getAttSpy).not.toHaveBeenCalled();
    expect(saveAttSpy).not.toHaveBeenCalled();
    expect(getAssignSpy).not.toHaveBeenCalled();
  });
  function setup(){
 vi.spyOn(institutionApi,'getTeacherAssignments').mockResolvedValue([{class_id:1,subject_id:1},{class_id:1,subject_id:2}]);
 vi.spyOn(institutionApi,'getClassSubjects').mockResolvedValue([{id:1,name:'Math'},{id:2,name:'English'}]);
 vi.spyOn(institutionApi,'getStudents').mockResolvedValue([{id:101,full_name:'Example'}]);
 vi.spyOn(academicsApi,'saveAttendance').mockResolvedValue({saved_count:1});
}
it("keeps save disabled when loading fails",async()=>{
 setup();
 vi.spyOn(academicsApi,"getAttendance").mockRejectedValue(new Error("offline"));
 render(<AttendanceEntry/>);
 await screen.findByText("Retry load");
 expect(screen.getByRole("button",{name:/save attendance/i})).toBeDisabled();
 academicsApi.getAttendance.mockResolvedValue([]);
 fireEvent.click(screen.getByText("Retry load"));
 await screen.findByText("Example");
 expect(screen.getByRole("button",{name:/save attendance/i})).toBeEnabled();
});
it("preserves mixed attendance on unedited save",async()=>{
 setup();
 vi.spyOn(academicsApi,"getAttendance").mockResolvedValue([{student_id:101,subject_id:1,status:"present"},{student_id:101,subject_id:2,status:"absent"}]);
 render(<AttendanceEntry/>);
 await screen.findByText("Example");
 fireEvent.click(screen.getByRole("button",{name:/save attendance/i}));

 expect(academicsApi.saveAttendance).not.toHaveBeenCalled();
});
});
