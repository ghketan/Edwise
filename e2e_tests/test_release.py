"""Built distribution journeys using only synthetic test accounts."""
import pytest
from playwright.sync_api import expect

from helpers.auth import ui_login
from helpers.seed_helpers import ADMIN_CREDS, TEACHER_SARAH_CREDS, STUDENT_1_CREDS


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
