"""Access rules, checked against every route the application really has."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

from app.main import create_app
from conftest import Env
from support import API, assert_error, make_settings, new_batch, pdf, upload

PUBLIC = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/setup/status"),
    ("POST", "/api/v1/setup/admin"),
    ("POST", "/api/v1/auth/login"),
    ("GET", "/api/v1/docs"),
    ("GET", "/api/v1/docs/{asset}"),
    ("GET", "/api/v1/openapi.json"),
}

# Lowest role that may use each protected route.
REQUIRED_ROLE = {
    ("POST", "/api/v1/auth/logout"): "viewer",
    ("GET", "/api/v1/auth/me"): "viewer",
    ("GET", "/api/v1/users"): "admin",
    ("POST", "/api/v1/users"): "admin",
    ("PATCH", "/api/v1/users/{user_id}"): "admin",
    ("GET", "/api/v1/batches"): "viewer",
    ("POST", "/api/v1/batches"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}"): "viewer",
    ("PATCH", "/api/v1/batches/{batch_id}"): "reviewer",
    ("POST", "/api/v1/batches/{batch_id}/close"): "reviewer",
    ("POST", "/api/v1/batches/{batch_id}/reopen"): "admin",
    ("DELETE", "/api/v1/batches/{batch_id}"): "admin",
    ("POST", "/api/v1/batches/{batch_id}/documents"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/documents"): "viewer",
    ("GET", "/api/v1/documents/{document_id}"): "viewer",
    ("GET", "/api/v1/documents/{document_id}/file"): "viewer",
    ("DELETE", "/api/v1/documents/{document_id}"): "reviewer",
    ("PATCH", "/api/v1/documents/{document_id}"): "reviewer",
    ("PATCH", "/api/v1/documents/{document_id}/fields"): "reviewer",
    ("POST", "/api/v1/documents/{document_id}/verify"): "reviewer",
    ("POST", "/api/v1/documents/{document_id}/reprocess"): "reviewer",
    ("POST", "/api/v1/documents/{document_id}/manual"): "reviewer",
    ("GET", "/api/v1/documents/{document_id}/technical"): "viewer",
    ("GET", "/api/v1/documents/{document_id}/pages/{page_number}/image"): "viewer",
    ("GET", "/api/v1/documents/{document_id}/transactions"): "viewer",
    ("GET", "/api/v1/documents/{document_id}/mapping"): "viewer",
    ("PUT", "/api/v1/documents/{document_id}/mapping"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/invoices"): "viewer",
    ("GET", "/api/v1/batches/{batch_id}/receipts"): "viewer",
    ("GET", "/api/v1/batches/{batch_id}/transactions"): "viewer",
    ("GET", "/api/v1/batches/{batch_id}/events"): "viewer",
    ("GET", "/api/v1/jobs/{job_id}"): "viewer",
    ("POST", "/api/v1/jobs/{job_id}/cancel"): "reviewer",
    ("GET", "/api/v1/settings"): "admin",
    ("PUT", "/api/v1/settings"): "admin",
    ("GET", "/api/v1/batches/{batch_id}/summary"): "viewer",
    ("POST", "/api/v1/batches/{batch_id}/matching-runs"): "reviewer",
    ("POST", "/api/v1/batches/{batch_id}/validation-runs"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/matches"): "viewer",
    ("POST", "/api/v1/batches/{batch_id}/matches"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/candidates"): "viewer",
    ("GET", "/api/v1/matches/{match_id}"): "viewer",
    ("POST", "/api/v1/matches/{match_id}/approve"): "reviewer",
    ("POST", "/api/v1/matches/{match_id}/reject"): "reviewer",
    ("DELETE", "/api/v1/matches/{match_id}"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/exceptions"): "viewer",
    ("POST", "/api/v1/batches/{batch_id}/exceptions/decide"): "reviewer",
    ("GET", "/api/v1/exceptions/{exception_id}"): "viewer",
    ("POST", "/api/v1/exceptions/{exception_id}/approve"): "reviewer",
    ("POST", "/api/v1/exceptions/{exception_id}/reject"): "reviewer",
    ("POST", "/api/v1/exceptions/{exception_id}/reopen"): "reviewer",
    ("POST", "/api/v1/batches/{batch_id}/exports"): "reviewer",
    ("GET", "/api/v1/batches/{batch_id}/exports"): "viewer",
    ("GET", "/api/v1/exports/{export_id}"): "viewer",
    ("GET", "/api/v1/exports/{export_id}/download"): "viewer",
    ("GET", "/api/v1/audit"): "viewer",
    ("GET", "/api/v1/audit/actions"): "viewer",
    ("GET", "/api/v1/audit/verify"): "admin",
    ("POST", "/api/v1/evaluation/runs"): "admin",
    ("GET", "/api/v1/evaluation/runs"): "viewer",
    ("GET", "/api/v1/evaluation/runs/{run_id}"): "viewer",
    ("GET", "/api/v1/evaluation/runs/{run_id}/items"): "viewer",
    ("GET", "/api/v1/evaluation/datasets"): "viewer",
}
RANK = {"viewer": 0, "reviewer": 1, "admin": 2}
Route = tuple[str, str]


def routes_of(app: FastAPI) -> set[Route]:
    found = set()
    for route in iter_route_contexts(app.routes):
        # Fail on mounts and WebSockets instead of silently leaving them unchecked.
        assert route.methods, f"This test cannot inspect {route!r}"
        found |= {(method, str(route.path)) for method in route.methods if method != "HEAD"}
    return found


@pytest.fixture(scope="module")
def all_routes(tmp_path_factory: pytest.TempPathFactory) -> set[Route]:
    return routes_of(create_app(make_settings(tmp_path_factory.mktemp("unused"))))


def test_every_route_has_a_documented_access_rule(all_routes: set[Route]) -> None:
    assert all_routes == PUBLIC | set(REQUIRED_ROLE)


def request(client: httpx.Client, route: Route) -> httpx.Response:
    method, path = route
    for name in (
        "batch_id",
        "document_id",
        "user_id",
        "job_id",
        "page_number",
        "match_id",
        "exception_id",
        "run_id",
    ):
        path = path.replace(f"{{{name}}}", "999")
    return client.request(method, path.removeprefix(API))


def test_protected_routes_need_a_login(env: Env, all_routes: set[Route]) -> None:
    anonymous = env.anonymous()
    for route in all_routes - PUBLIC:
        assert_error(request(anonymous, route), 401, "NOT_AUTHENTICATED")


def test_role_matrix(env: Env) -> None:
    clients = {"viewer": env.viewer, "reviewer": env.reviewer, "admin": env.admin}
    for role, client in clients.items():
        for route, required in REQUIRED_ROLE.items():
            if route[1].endswith("/logout"):
                continue
            response = request(client, route)
            if RANK[role] < RANK[required]:
                assert_error(response, 403, "FORBIDDEN")
            else:
                assert response.status_code not in {401, 403}, (role, route)
                assert response.status_code < 500


def test_every_write_needs_the_csrf_header(env: Env, all_routes: set[Route]) -> None:
    for client in (env.admin, env.anonymous()):
        for value in (None, "XMLHttpRequest"):
            client.headers.pop("X-Requested-With", None)
            if value:
                client.headers["X-Requested-With"] = value
            for route in all_routes:
                if route[0] != "GET":
                    assert_error(request(client, route), 403, "CSRF_HEADER_MISSING")
    assert env.admin.get("/auth/me").status_code == 200


def test_reads_do_not_need_the_csrf_header(env: Env) -> None:
    del env.viewer.headers["X-Requested-With"]
    assert env.viewer.get("/batches").status_code == 200


def test_viewer_upload_is_refused_without_storing_anything(env: Env) -> None:
    batch = new_batch(env.reviewer)
    assert_error(upload(env.viewer, batch, ("a.pdf", pdf())), 403, "FORBIDDEN")
    assert list((env.data_dir / "tmp").iterdir()) == []
