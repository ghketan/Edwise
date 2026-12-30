"""Built distribution journeys using only synthetic test accounts."""
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect

from helpers.auth import auth_headers_for, select_marks_exam, ui_login, ui_logout
from helpers.seed_helpers import (
    ADMIN_CREDS, TEACHER_SARAH_CREDS, STUDENT_1_CREDS, CLASS_ID, SECTION_A_ID,
    STUDENT_1_ID, SUBJECT_MATH_ID, TEACHER_SARAH_ID, create_exam, fixture_today,
)


@pytest.mark.browser
@pytest.mark.parametrize("creds,path", [
    (ADMIN_CREDS, "/admin"),
    (TEACHER_SARAH_CREDS, "/teacher"),
    (STUDENT_1_CREDS, "/student"),
])
def test_release_role_journey(browser_context, frontend_url, creds, path):
    page = browser_context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda r: errors.append(str(r.status))
            if "/api/" in r.url and r.status >= 500 else None)
    ui_login(page, frontend_url, *creds, expected_url_part=path)
    expect(page.locator("main")).to_be_visible()
    if path == "/teacher":
        page.goto(frontend_url + "/teacher/marks")
        expect(page.get_by_role("button", name="Save Marks")).to_be_enabled(timeout=15000)
        page.goto(frontend_url + "/teacher/attendance")
        expect(page.get_by_role("button", name="Save Attendance")).to_be_enabled(timeout=15000)
    if path == "/admin" and __import__("os").getenv("EDWISE_E2E_BUILT"):
        expect(page.get_by_text("ML Model Registry")).to_have_count(0)
    if path == "/student" and __import__("os").getenv("EDWISE_E2E_BUILT"):
        expect(page.get_by_text("What-If Simulator")).to_have_count(0)
    page.reload()
    expect(page.locator("main")).to_be_visible(timeout=15000)
    assert not errors

@pytest.mark.browser
def test_filtered_exam_save_roundtrip(fresh_isolated_stack):
    stack, page, _ = fresh_isolated_stack
    client = stack.api_client
    headers = auth_headers_for(client, TEACHER_SARAH_CREDS)

    def marks(exam_id):
        response = client.get(f"/api/v1/marks/exam/{exam_id}", headers=headers)
        assert response.status_code == 200
        return response.json()

    initial = marks(1)
    assert initial
    final = create_exam(client, headers, name="Release final", exam_type="final")
    ui_login(page, stack.frontend_url, *TEACHER_SARAH_CREDS, expected_url_part="/teacher")
    page.goto(stack.frontend_url + "/teacher/marks")
    select_marks_exam(page, 1)
    page.locator("select").filter(has_text="All Types").select_option("final")
    expect(page.get_by_label("Exam", exact=True)).to_have_value(str(final["id"]))
    save = page.get_by_role("button", name="Save Marks")
    expect(save).to_be_enabled()
    page.get_by_role("row").filter(has_text="STU1001").get_by_role("spinbutton").fill("73")
    with page.expect_response(lambda r: r.url.endswith("/api/v1/marks") and r.request.method == "PUT") as response:
        save.click()
    assert response.value.status == 200
    assert marks(1) == initial
    saved = marks(final["id"])
    assert len(saved) == 1 and saved[0]["score"] == 73


@pytest.mark.browser
def test_import_to_teacher_follow_up_roundtrip(fresh_isolated_stack):
    stack, page, _ = fresh_isolated_stack
    client = stack.api_client
    headers = auth_headers_for(client, ADMIN_CREDS)
    session = client.get("/api/v1/institution/sessions/active", headers=headers).json()
    review_date = min(fixture_today(), date.fromisoformat(session["end_date"]))
    previous = create_exam(client, headers, name="Support baseline", exam_type="support quiz",
                           exam_date=review_date - timedelta(days=2))
    latest = create_exam(client, headers, name="Support assessment", exam_type="support quiz", exam_date=review_date)
    initial = client.put("/api/v1/marks", headers=headers, json={"exam_id": previous["id"],
        "entries": [{"student_id": STUDENT_1_ID, "score": 80, "expected_version": 0}],
    })
    assert initial.status_code == 200, initial.text

    ui_login(page, stack.frontend_url, *ADMIN_CREDS, expected_url_part="/admin")
    page.get_by_role("link", name="School Imports").click()
    page.get_by_label("Records to import").select_option("marks")
    page.locator('select[name="class_id"]').select_option(str(CLASS_ID))
    page.locator('select[name="section_id"]').select_option(str(SECTION_A_ID))
    page.locator('select[name="exam_id"]').select_option(str(latest["id"]))
    page.get_by_label("Source file").set_input_files({"name": "school.csv", "mimeType": "text/csv",
        "buffer": b"Admission Number,Score\nSTU1001,40\n"})
    page.get_by_role("button", name="Preview rows").click()
    expect(page.get_by_text("Create record")).to_be_visible()
    page.get_by_role("button", name="Apply import").click()
    expect(page.get_by_text("1 record changed.", exact=False)).to_be_visible()

    def open_review():
        page.get_by_role("link", name="Student Support").click()
        expect(page.get_by_role("heading", name="Student support", exact=True)).to_be_visible()
        page.locator('select[name="class_id"]').select_option(str(CLASS_ID))
        page.locator('select[name="section_id"]').select_option(str(SECTION_A_ID))
        page.locator('select[name="subject_id"]').select_option(str(SUBJECT_MATH_ID))
        page.get_by_text("Review dates and thresholds", exact=True).click()
        page.get_by_label("Review end date").fill(review_date.isoformat())
        page.get_by_role("button", name="Load review").click()

    open_review()
    student = page.get_by_role("region", name="Review queue").get_by_role("listitem").filter(has_text="STU1001")
    student.get_by_role("button", name="Assign", exact=True).click()
    editor = page.get_by_role("form", name="Follow-up details")
    editor.get_by_label("Teacher").select_option(str(TEACHER_SARAH_ID))
    editor.get_by_label("Action", exact=True).fill("Practice three examples")
    editor.get_by_role("button", name="Assign follow-up").click()
    expect(page.get_by_role("region", name="Follow-ups").get_by_text("Practice three examples")).to_be_visible()

    ui_logout(page)
    ui_login(page, stack.frontend_url, *TEACHER_SARAH_CREDS, expected_url_part="/teacher")
    open_review()
    follow_ups = page.get_by_role("region", name="My follow-ups")
    follow_ups.get_by_role("button", name="Record action").click()
    editor.get_by_label("What was done?").fill("Reviewed the three practice problems")
    editor.get_by_role("button", name="Save update").click()
    follow_ups.get_by_role("button", name="Record check-in").click()
    editor.get_by_label("Outcome").select_option("improved")
    editor.get_by_label("Measure").select_option("marks")
    editor.get_by_label("Observed amount").fill("80")
    editor.get_by_label("Possible amount").fill("100")
    editor.get_by_label("What did the recheck show?").fill("Scored 80 out of 100 on the next quiz")
    editor.get_by_role("button", name="Save update").click()
    expect(follow_ups.get_by_text("Improved", exact=True)).to_be_visible()
    follow_ups.get_by_role("button", name="View history").click()
    expect(follow_ups.get_by_text("Scored 80 out of 100 on the next quiz")).to_be_visible()


@pytest.mark.browser
def test_coordinator_grant_and_weekly_downloads(fresh_isolated_stack):
    stack, page, _ = fresh_isolated_stack
    client = stack.api_client
    admin = auth_headers_for(client, ADMIN_CREDS)
    username, password = "release_coordinator", "Coordinator@2026"
    created = client.post("/api/v1/users", headers=admin, json={
        "username": username, "password": password, "role": "COORDINATOR",
    })
    assert created.status_code == 200, created.text

    ui_login(page, stack.frontend_url, *ADMIN_CREDS, expected_url_part="/admin")
    page.get_by_role("link", name="User Accounts").click()
    page.get_by_role("row").filter(has_text=username).get_by_role("link", name="Manage access").click()
    expect(page.get_by_role("heading", name="Coordinator access")).to_be_visible()
    page.locator('select[name="class_id"]').select_option(str(CLASS_ID))
    page.locator('select[name="section_id"]').select_option(str(SECTION_A_ID))
    page.get_by_role("button", name="Grant access").click()
    expect(page.get_by_text("Assignment granted.")).to_be_visible()

    ui_logout(page)
    ui_login(page, stack.frontend_url, username, password, expected_url_part="/account/password")
    page.get_by_label("Current password", exact=True).fill(password)
    page.get_by_label("New password", exact=True).fill("CoordinatorOwn@2026")
    page.get_by_label("Confirm new password", exact=True).fill("CoordinatorOwn@2026")
    page.get_by_role("button", name="Change password").click()
    expect(page.get_by_role("heading", name="Coordinator workspace")).to_be_visible()
    expect(page.get_by_role("link", name="User Accounts")).to_have_count(0)
    page.get_by_role("link", name="Weekly Review").click()
    expect(page.get_by_role("heading", name="Weekly review", exact=True)).to_be_visible()
    page.locator('select[name="class_id"]').select_option(str(CLASS_ID))
    sections = page.locator('select[name="section_id"]')
    expect(sections.locator(f'option[value="{SECTION_A_ID}"]')).to_have_count(1)
    expect(sections.locator('option')).to_have_count(2)  # placeholder and the one assigned section
    page.locator('select[name="subject_id"]').select_option(str(SUBJECT_MATH_ID))
    page.get_by_role("button", name="Load weekly review").click()
    expect(page.get_by_role("rowheader", name="Overdue at week end")).to_be_visible()
    for name, ext in (("PDF", ".pdf"), ("Excel", ".xlsx")):
        with page.expect_download() as download:
            page.get_by_role("button", name=f"Download {name}").click()
        assert download.value.suggested_filename.endswith(ext)
