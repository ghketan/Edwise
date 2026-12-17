"""Built distribution journeys using only synthetic test accounts."""
import pytest
from playwright.sync_api import expect

from helpers.auth import auth_headers_for, select_marks_exam, ui_login
from helpers.seed_helpers import ADMIN_CREDS, TEACHER_SARAH_CREDS, STUDENT_1_CREDS, create_exam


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
