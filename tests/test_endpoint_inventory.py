"""
Endpoint inventory: every route under /api/v1 must demand authentication, and routes protected by a role
check must refuse the other roles. New routes are picked up automatically, so a forgotten auth dependency
fails this test instead of reaching production.

Run:  python -m pytest tests/test_endpoint_inventory.py -q
(Written against the patched code; could not be executed where the patch was prepared.)
"""
import os
import re

os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///./test_edwise.db"
os.environ["SECRET_KEY"] = "test-only-" + "i" * 48
os.environ["DEMO_MODE"] = "false"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.core.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.core.rate_limit import reset_all_limiters  # noqa: E402
from backend.app.core.security import get_password_hash  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.user import User, UserRole  # noqa: E402

PW = "Sup3r-secret-pw"
V1 = "/api/v1"

# The ONLY endpoints reachable without signing in. Adding to this list is a deliberate security decision.
PUBLIC = {
    ("POST", f"{V1}/auth/login"),
    ("POST", f"{V1}/auth/register-student"),
    ("POST", f"{V1}/auth/refresh"),
    ("GET", f"{V1}/institution/classes"),        # class dropdown on the claim form
    ("GET", f"{V1}/legal/privacy"),
    ("GET", f"{V1}/legal/privacy-policy"),
    ("GET", f"{V1}/legal/terms"),
    ("GET", f"{V1}/legal/terms-of-service"),
    ("GET", f"{V1}/legal/{{doc_type}}"),
}


def _iter_effective_routes(routes):
    """Yield route-like objects with .path, .methods, and .dependant across FastAPI versions."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                yield ctx


def api_routes():
    for route in _iter_effective_routes(app.routes):
        if getattr(route, "path", "").startswith(V1):
            for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                yield method, route


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def required_roles(route):
    """Roles allowed by a require_roles(...) dependency on the route, or None when there is none."""
    found = []

    def walk(dependant):
        for dep in dependant.dependencies:
            if getattr(dep.call, "__name__", "") == "role_checker" and dep.call.__closure__:
                for cell in dep.call.__closure__:
                    if isinstance(cell.cell_contents, tuple):
                        found.append(set(cell.cell_contents))
            walk(dep)

    walk(route.dependant)
    return found[0] if found else None


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        db = SessionLocal()
        for name, role in (("inv_admin", UserRole.ADMINISTRATOR), ("inv_teacher", UserRole.TEACHER),
                           ("inv_student", UserRole.STUDENT), ("inv_coordinator", UserRole.COORDINATOR)):
            db.add(User(username=name, hashed_password=get_password_hash(PW), role=role,
                        is_active=True, is_verified=True))
        db.commit()
        db.close()
        yield c
    engine.dispose()
    try:
        os.remove("test_edwise.db")
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _fresh_limits():
    reset_all_limiters()


def headers_for(client, username):
    r = client.post(f"{V1}/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def send(client, method, path, headers=None):
    kwargs = {"headers": headers or {}}
    if method in ("POST", "PUT", "PATCH"):
        kwargs["json"] = {}
    return client.request(method, concrete(path), **kwargs)


def test_inventory_is_not_empty():
    assert len(list(api_routes())) > 40  # guards against the test silently checking nothing


def test_every_non_public_route_rejects_anonymous_callers(client):
    offenders = []
    for method, route in api_routes():
        if (method, route.path) in PUBLIC:
            continue
        status = send(client, method, route.path).status_code
        if status not in (401, 403):
            offenders.append(f"{method} {route.path} -> {status}")
    assert not offenders, "Routes reachable without authentication:\n" + "\n".join(offenders)


def test_role_protected_routes_refuse_the_other_roles(client):
    tokens = {
        UserRole.ADMINISTRATOR: headers_for(client, "inv_admin"),
        UserRole.TEACHER: headers_for(client, "inv_teacher"),
        UserRole.STUDENT: headers_for(client, "inv_student"),
        UserRole.COORDINATOR: headers_for(client, "inv_coordinator"),
    }
    offenders = []
    checked = 0
    for method, route in api_routes():
        allowed = required_roles(route)
        if not allowed:
            continue
        for role, hdr in tokens.items():
            if role in allowed:
                continue
            checked += 1
            status = send(client, method, route.path, hdr).status_code
            if status != 403:
                offenders.append(f"{role.value} {method} {route.path} -> {status} (expected 403)")
    assert checked > 20, "role introspection found almost no role-protected routes; update required_roles()"
    assert not offenders, "\n".join(offenders)


def test_public_list_is_exactly_what_the_app_exposes(client):
    exposed = {(m, r.path) for m, r in api_routes()}
    stale = PUBLIC - exposed
    assert not stale, f"PUBLIC lists routes that no longer exist: {stale}"
