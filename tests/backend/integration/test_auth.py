import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from conftest import Env, RunApp
from support import PASSWORD, assert_error, audit_entries, chain_status, new_client

SETUP = {"username": "Owner", "display_name": " Olive Owner ", "password": PASSWORD}


def test_setup_creates_an_admin_once_and_logs_in(fresh: TestClient) -> None:
    assert fresh.get("/setup/status").json() == {"needs_setup": True}
    assert_error(fresh.get("/auth/me"), 401, "NOT_AUTHENTICATED")

    response = fresh.post("/setup/admin", json=SETUP)
    assert response.status_code == 201
    user = response.json()
    assert set(user) == {
        "id",
        "username",
        "display_name",
        "role",
        "is_active",
        "created_at",
        "last_login_at",
    }
    assert (user["role"], user["is_active"], user["display_name"]) == ("admin", True, "Olive Owner")
    assert user["created_at"].endswith("Z")
    assert fresh.get("/auth/me").json() == user

    assert fresh.get("/setup/status").json() == {"needs_setup": False}
    again = fresh.post("/setup/admin", json=SETUP | {"username": "second"})
    assert_error(again, 409, "SETUP_ALREADY_COMPLETE")


def test_concurrent_setup_creates_one_admin(run_app: RunApp) -> None:
    app = run_app()

    def set_up(number: int) -> int:
        body = SETUP | {"username": f"owner{number}"}
        return new_client(app).post("/setup/admin", json=body).status_code

    with ThreadPoolExecutor(6) as pool:
        statuses = sorted(pool.map(set_up, range(6)))
    assert statuses == [201, 409, 409, 409, 409, 409]
    assert len(audit_entries(app.state.container.db)) == 2


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"username": "ab"}, "username"),
        ({"username": "has space"}, "username"),
        ({"username": "x" * 51}, "username"),
        ({"username": "naïve"}, "username"),
        ({"password": "too short"}, "password"),
        ({"password": "x" * 129}, "password"),
        ({"password": 1234567890}, "password"),
        ({"password": "\ud800" * 12}, "password"),
        ({"display_name": "   "}, "display_name"),
        ({"display_name": "x" * 101}, "display_name"),
        ({"display_name": "a\nb"}, "display_name"),
        ({"role": "admin"}, "role"),
    ],
)
def test_setup_validation(fresh: TestClient, change: dict[str, object], field: str) -> None:
    # json.dumps keeps a lone surrogate as an escape, as a hostile client could.
    content = json.dumps(SETUP | change)
    headers = {"Content-Type": "application/json"}
    response = fresh.post("/setup/admin", content=content, headers=headers)
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert [detail["field"] for detail in error["details"]] == [field]
    assert "Value error" not in error["details"][0]["issue"]
    assert fresh.get("/setup/status").json() == {"needs_setup": True}


def test_login_ignores_username_case_and_sets_a_safe_cookie(env: Env) -> None:
    client = env.anonymous()
    response = client.post("/auth/login", json={"username": " ADMIN ", "password": PASSWORD})
    assert response.status_code == 200
    assert response.json()["username"] == "admin"
    assert response.json()["last_login_at"] is not None
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("dm_session=")
    for attribute in ("HttpOnly", "SameSite=lax", "Max-Age=43200", "Path=/"):
        assert attribute in cookie
    assert client.get("/auth/me").status_code == 200


@pytest.mark.parametrize(
    ("username", "password"), [("admin", "wrong password"), ("nobody", PASSWORD), ("x", "y")]
)
def test_failed_logins_look_the_same(env: Env, username: str, password: str) -> None:
    client = env.anonymous()
    response = client.post("/auth/login", json={"username": username, "password": password})
    error = assert_error(response, 401, "INVALID_CREDENTIALS")
    assert error["message"] == "Wrong username or password."
    assert "set-cookie" not in response.headers


def test_lockout_per_username(env: Env) -> None:
    client = env.anonymous()
    for name in ("admin", "ADMIN", "Admin", "admin", "aDmin"):
        response = client.post("/auth/login", json={"username": name, "password": "wrong"})
        assert_error(response, 401, "INVALID_CREDENTIALS")

    good = {"username": "admin", "password": PASSWORD}
    locked = client.post("/auth/login", json=good)
    assert_error(locked, 429, "RATE_LIMITED")
    assert 0 < int(locked.headers["retry-after"]) <= 900
    assert env.login("viewer").get("/auth/me").status_code == 200
    assert env.admin.get("/auth/me").status_code == 200, "existing sessions are unaffected"

    limiter = env.services.limiter
    now = limiter.clock()
    limiter.clock = lambda: now + 901
    assert client.post("/auth/login", json=good).status_code == 200


def test_password_reset_releases_a_locked_out_user(env: Env) -> None:
    viewer_id = env.login("viewer").get("/auth/me").json()["id"]
    client = env.anonymous()
    for _ in range(5):
        client.post("/auth/login", json={"username": "viewer", "password": "wrong"})
    new = {"username": "viewer", "password": "a brand new password"}
    assert_error(client.post("/auth/login", json=new), 429, "RATE_LIMITED")

    # Other changes do not release the lock.
    assert env.admin.patch(f"/users/{viewer_id}", json={"display_name": "V"}).status_code == 200
    assert_error(client.post("/auth/login", json=new), 429, "RATE_LIMITED")

    reset = env.admin.patch(f"/users/{viewer_id}", json={"password": new["password"]})
    assert reset.status_code == 200
    assert client.post("/auth/login", json=new).status_code == 200


def test_idle_expiry_slides_with_activity(env: Env) -> None:
    sessions = env.services.sessions
    start = sessions.clock()
    hour = 3600

    assert "set-cookie" not in env.viewer.get("/auth/me").headers
    sessions.clock = lambda: start + 11 * hour
    renewed = env.viewer.get("/batches/999")
    assert renewed.status_code == 404
    assert "dm_session=" in renewed.headers["set-cookie"], "errors count as activity too"

    sessions.clock = lambda: start + 22 * hour
    assert env.viewer.get("/auth/me").status_code == 200
    assert_error(env.reviewer.get("/auth/me"), 401, "NOT_AUTHENTICATED")


def test_forged_cookie(env: Env) -> None:
    client = env.anonymous()
    payload, signature = env.admin.cookies["dm_session"].rsplit(".", 1)
    client.cookies.set("dm_session", f"{payload}.{signature[::-1]}")
    assert_error(client.get("/auth/me"), 401, "NOT_AUTHENTICATED")


def test_logout_clears_the_cookie_even_when_renewal_is_due(env: Env) -> None:
    sessions = env.services.sessions
    start = sessions.clock()
    sessions.clock = lambda: start + 3600
    response = env.viewer.post("/auth/logout")
    assert response.status_code == 204
    assert response.content == b""
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 1
    assert "Max-Age=0" in cookies[0]
    assert_error(env.viewer.get("/auth/me"), 401, "NOT_AUTHENTICATED")


# --- User management ---


def user_id(client: TestClient) -> int:
    return int(client.get("/auth/me").json()["id"])


def test_deactivation_takes_effect_at_once(env: Env) -> None:
    viewer = user_id(env.viewer)
    response = env.admin.patch(f"/users/{viewer}", json={"is_active": False})
    assert response.json()["is_active"] is False
    assert_error(env.viewer.get("/auth/me"), 401, "NOT_AUTHENTICATED")
    credentials = {"username": "viewer", "password": PASSWORD}
    login = env.anonymous().post("/auth/login", json=credentials)
    assert_error(login, 401, "INVALID_CREDENTIALS")
    env.admin.patch(f"/users/{viewer}", json={"is_active": True})
    assert env.login("viewer").get("/auth/me").status_code == 200


def test_role_change_takes_effect_at_once(env: Env) -> None:
    body = {"name": "x", "currency": "MYR"}
    assert_error(env.viewer.post("/batches", json=body), 403, "FORBIDDEN")
    env.admin.patch(f"/users/{user_id(env.viewer)}", json={"role": "reviewer"})
    assert env.viewer.post("/batches", json=body).status_code == 201


def test_password_reset_ends_sessions(env: Env) -> None:
    new_password = "another long password"
    env.admin.patch(f"/users/{user_id(env.viewer)}", json={"password": new_password})
    assert_error(env.viewer.get("/auth/me"), 401, "NOT_AUTHENTICATED")
    env.login("viewer", new_password)


def test_changing_your_own_password_keeps_only_this_session(env: Env) -> None:
    other = env.login("admin")
    body = {"password": "another long password"}
    assert env.admin.patch(f"/users/{user_id(env.admin)}", json=body).status_code == 200
    assert env.admin.get("/auth/me").status_code == 200
    assert_error(other.get("/auth/me"), 401, "NOT_AUTHENTICATED")


@pytest.mark.parametrize("change", [{"role": "viewer"}, {"is_active": False}])
def test_the_last_active_admin_must_remain(env: Env, change: dict[str, object]) -> None:
    admin = user_id(env.admin)
    response = env.admin.patch(f"/users/{admin}", json=change)
    assert_error(response, 409, "INVALID_STATE_TRANSITION")

    env.admin.patch(f"/users/{user_id(env.reviewer)}", json={"role": "admin"})
    assert env.admin.patch(f"/users/{admin}", json=change).status_code == 200


def test_usernames_are_unique_ignoring_case(env: Env) -> None:
    body = {"username": "VIEWER", "display_name": "x", "password": PASSWORD, "role": "viewer"}
    assert_error(env.admin.post("/users", json=body), 409, "USERNAME_TAKEN")


@pytest.mark.parametrize(
    "body",
    [
        {"role": None},
        {"password": None},
        {"role": "owner"},
        {"is_active": "yes"},
        {"username": "renamed"},
        {"password": "short"},
    ],
)
def test_user_update_validation(env: Env, body: dict[str, object]) -> None:
    error = assert_error(env.admin.patch("/users/1", json=body), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == next(iter(body))


def test_unknown_user(env: Env) -> None:
    assert_error(env.admin.patch("/users/999", json={"role": "viewer"}), 404, "NOT_FOUND")


def test_user_list_is_paged(env: Env) -> None:
    page = env.admin.get("/users", params={"page": 2, "page_size": 2}).json()
    assert [user["username"] for user in page["items"]] == ["viewer"]
    assert (page["page"], page["page_size"], page["total"]) == (2, 2, 3)


def test_user_audit_never_contains_credentials(env: Env) -> None:
    viewer = user_id(env.viewer)
    env.admin.patch(f"/users/{viewer}", json={"password": "brand new password", "role": "admin"})
    env.admin.patch(f"/users/{viewer}", json={"role": "admin"})  # Changes nothing.
    entries = audit_entries(env.services.db)
    assert [entry.action for entry in entries] == [
        "USER_CREATED",
        "USER_LOGIN",
        "USER_CREATED",
        "USER_CREATED",
        "USER_LOGIN",
        "USER_LOGIN",
        "USER_UPDATED",
    ]
    assert '"password_changed":true' in str(entries[-1].metadata_json)
    everything = " ".join(str(value) for entry in entries for value in vars(entry).values())
    assert "argon2" not in everything
    assert "brand new password" not in everything
    assert chain_status(env.services.db).valid
