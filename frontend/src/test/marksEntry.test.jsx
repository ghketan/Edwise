import {it,expect,vi} from "vitest";
import React from "react";
import {render,screen,fireEvent,waitFor} from "@testing-library/react";
import MarksEntry from "../pages/teacher/MarksEntry.jsx";
vi.mock("../context/AuthContext",()=>({useAuth:()=>({activeSession:{id:1},isAdmin:true})}));
vi.mock("../api/institution",()=>({institutionApi:{getClasses:async()=>[{id:1,name:"C"}],getClassSubjects:async()=>[{id:1,name:"Math"}],getStudents:async()=>[{id:22,full_name:"Example"}]}}));
vi.mock("../api/academics",()=>({academicsApi:{getExams:async()=>[{id:41,name:"Alpha",exam_type:"unit_test",max_marks:100},{id:42,name:"Beta",exam_type:"final",max_marks:100}],getMarksForExam:async(id)=>id===41?[{student_id:22,score:61}]:[{student_id:22,score:72,version:3}],saveMarks:vi.fn(async()=>({saved_count:1}))}}));
import {academicsApi} from "../api/academics";
it("exam filter keeps displayed and submitted exams aligned",async()=>{
render(<MarksEntry/>);
const score=await screen.findByDisplayValue("61");
fireEvent.change(screen.getByDisplayValue("All Types"),{target:{value:"final"}});
const selected=screen.getByRole("option",{name:/Beta/}).parentElement.value;
await screen.findByDisplayValue("72");
fireEvent.change(score,{target:{value:"68"}});
expect(selected).toEqual("42");
fireEvent.click(screen.getByText("Save Marks"));
fireEvent.change(screen.getByPlaceholderText(/Re-evaluation/),{target:{value:"Synthetic review test"}});
fireEvent.click(screen.getByText("Confirm & Save"));
await waitFor(()=>expect(academicsApi.saveMarks).toHaveBeenCalled());
expect(academicsApi.saveMarks.mock.calls[0][0].exam_id).toEqual(Number(selected));
});

it('compares a conflicting save without rebasing or changing the draft', async () => {
  academicsApi.saveMarks.mockClear().mockRejectedValue({ response: { status: 409 } });
  render(<MarksEntry />);
  await screen.findByDisplayValue('61');
  fireEvent.change(screen.getByDisplayValue('All Types'), { target: { value: 'final' } });
  const score = await screen.findByDisplayValue('72');
  fireEvent.change(score, { target: { value: '68' } });
  const submit = () => {
    fireEvent.click(screen.getByText('Save Marks'));
    fireEvent.change(screen.getByPlaceholderText(/Re-evaluation/), { target: { value: 'Check version' } });
    fireEvent.click(screen.getByText('Confirm & Save'));
  };
  submit();
  const compare = await screen.findByText('Compare with saved records');
  const read = vi.spyOn(academicsApi, 'getMarksForExam')
    .mockResolvedValueOnce([{ student_id: 22, score: 81, version: 4 }]);
  fireEvent.click(compare);
  await screen.findByText('81 (v4)');
  expect(screen.getByDisplayValue('68')).toBeInTheDocument();
  submit();
  await waitFor(() => expect(academicsApi.saveMarks).toHaveBeenCalledTimes(2));
  expect(academicsApi.saveMarks.mock.calls[1][0].entries[0].expected_version).toEqual(3);
  read.mockRestore();
  academicsApi.saveMarks.mockResolvedValue({ saved_count: 1 });
});

it('keeps marks unavailable after a failed read or empty filter', async () => {
  const read = vi.spyOn(academicsApi, 'getMarksForExam').mockRejectedValueOnce(new Error('offline'));
  render(<MarksEntry />);
  const reload = await screen.findByText('Reload marks');
  expect(screen.getByText('Save Marks')).toBeDisabled();
  fireEvent.click(reload);
  await screen.findByDisplayValue('61');
  fireEvent.change(screen.getByDisplayValue('All Types'), { target: { value: 'quiz' } });
  expect(screen.getByText('Save Marks')).toBeDisabled();
  expect(screen.queryByDisplayValue('61')).not.toBeInTheDocument();
  read.mockRestore();
});

it('retains unsaved marks when a filter change is cancelled', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  render(<MarksEntry />);
  fireEvent.change(await screen.findByDisplayValue('61'), { target: { value: '64' } });
  fireEvent.change(screen.getByDisplayValue('All Types'), { target: { value: 'final' } });
  expect(confirm).toHaveBeenCalled();
  expect(screen.getByLabelText('Exam')).toHaveValue('41');
  expect(screen.getByDisplayValue('64')).toBeInTheDocument();
  confirm.mockRestore();
});
