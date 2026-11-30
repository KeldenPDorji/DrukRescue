"""TASKS.md A3: change password, and lockout after too many wrong ones."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app import lockout
from app.models import Base, LoginAttempts
from drukcommon.timeutil import utcnow

EMAIL, PASSWORD = "pema@x.bt", "password123"


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = utcnow()

        def forward(self, seconds):
            self.now += timedelta(seconds=seconds)

    c = Clock()
    monkeypatch.setattr(lockout, "utcnow", lambda: c.now)
    return c


@pytest.fixture
def user(client):
    res = client.post("/auth/register", json={"name": "Pema", "email": EMAIL, "password": PASSWORD})
    return {"X-User-Id": res.json()["user"]["id"], "X-User-Role": "CITIZEN"}


def login(client, password=PASSWORD, email=EMAIL):
    return client.post("/auth/login", json={"email": email, "password": password})


def change(client, headers, old=PASSWORD, new="new-password-456"):
    return client.post("/auth/password", json={"old_password": old, "new_password": new}, headers=headers)


# --- change password ------------------------------------------------------------------------
def test_change_password(client, user):
    assert change(client, user).status_code == 204
    assert login(client).status_code == 401
    assert login(client, "new-password-456").status_code == 200


def test_change_needs_the_old_password(client, user):
    res = change(client, user, old="wrong-password")
    assert res.status_code == 403
    assert login(client).status_code == 200  # unchanged


@pytest.mark.parametrize(("new", "status"), [("short", 422), ("x" * 129, 422), (PASSWORD, 400)])
def test_new_password_rules(client, user, new, status):
    assert change(client, user, new=new).status_code == status
    assert login(client).status_code == 200


def test_change_only_affects_your_own_account(client, user):
    client.post("/auth/register", json={"name": "B", "email": "b@x.bt", "password": PASSWORD})
    change(client, user)
    assert login(client, email="b@x.bt").status_code == 200


def test_change_needs_identity(client, user):
    assert client.post("/auth/password", json={"old_password": PASSWORD, "new_password": "whatever-1"}).status_code == 401
    stranger = {"X-User-Id": "nobody", "X-User-Role": "CITIZEN"}
    assert change(client, stranger).status_code == 404


def test_guessing_the_old_password_is_locked_but_login_still_works(client, user):
    assert [change(client, user, old=f"guess-{n}").status_code for n in range(6)] == [403] * 5 + [429]
    assert change(client, user).status_code == 429  # even with the right one
    assert login(client).status_code == 200  # whoever holds a stolen token can't lock the owner out


def test_a_successful_change_resets_the_count(client, user):
    for _ in range(4):
        change(client, user, old="wrong-password")
    assert change(client, user).status_code == 204
    codes = [change(client, user, old="wrong-password").status_code for _ in range(4)]
    assert codes == [403] * 4


# --- lockout --------------------------------------------------------------------------------
def test_locks_after_five_wrong_passwords(client, user):
    assert [login(client, "wrong-pass").status_code for _ in range(5)] == [401] * 5
    res = login(client)  # the right password is refused too: otherwise guessing could simply continue
    assert res.status_code == 429
    assert 0 < int(res.headers["Retry-After"]) <= 900


def test_lock_ends_and_the_count_starts_again(client, user, clock):
    for _ in range(5):
        login(client, "wrong-pass")
    clock.forward(899)
    assert login(client).status_code == 429
    clock.forward(1)
    assert [login(client, "wrong-pass").status_code for _ in range(4)] == [401] * 4
    assert login(client).status_code == 200


def test_trying_while_locked_does_not_extend_the_lock(client, user, clock):
    for _ in range(5):
        login(client, "wrong-pass")
    for _ in range(10):
        clock.forward(60)
        assert login(client, "wrong-pass").status_code == 429
    clock.forward(300)
    assert login(client).status_code == 200


def test_success_resets_the_count(client, user):
    for _ in range(3):
        assert [login(client, "wrong-pass").status_code for _ in range(4)] == [401] * 4
        assert login(client).status_code == 200


def test_the_fifth_attempt_may_still_succeed(client, user):
    for _ in range(4):
        login(client, "wrong-pass")
    assert login(client).status_code == 200
    assert login(client).status_code == 200


def test_old_failures_are_forgotten(client, user, clock):
    for _ in range(4):
        login(client, "wrong-pass")
    clock.forward(901)
    assert [login(client, "wrong-pass").status_code for _ in range(4)] == [401] * 4


def test_accounts_are_independent_and_email_case_is_ignored(client, user):
    for email in (EMAIL, EMAIL.upper(), "Pema@X.bt", EMAIL, EMAIL):
        login(client, "wrong-pass", email=email)
    assert login(client).status_code == 429
    admin = client.post("/auth/login", json={"email": "admin@drukrescue.bt", "password": "admin-password-123"})
    assert admin.status_code == 200


def test_logging_in_elsewhere_does_not_reset_another_accounts_lock(client, user):
    """Otherwise an attacker could keep guessing by logging in to their own account in between."""
    client.post("/auth/register", json={"name": "B", "email": "attacker@x.bt", "password": PASSWORD})
    for _ in range(5):
        login(client, "wrong-pass")
        login(client, email="attacker@x.bt")
    assert login(client).status_code == 429


def test_unknown_emails_behave_exactly_like_real_ones(client, user):
    def run(email):
        return [(r.status_code, r.json()["detail"]) for r in (login(client, "wrong-pass", email=email) for _ in range(6))]

    assert run("nobody@x.bt") == run(EMAIL)


def test_emails_are_not_stored(client, user):
    from app.main import database

    login(client, "wrong-pass")
    with database.session() as db:
        rows = db.query(LoginAttempts).all()
    assert len(rows) == 1 and "pema" not in rows[0].key and len(rows[0].key) == 64


def test_stale_rows_are_cleaned_up(client, user, clock):
    from app.main import database

    for n in range(10):
        login(client, "wrong-pass", email=f"random{n}@x.bt")
    clock.forward(901)
    login(client, "wrong-pass", email="another@x.bt")
    with database.session() as db:
        assert db.query(LoginAttempts).count() == 1


def test_parallel_guesses_cannot_slip_past_the_limit(tmp_path):
    """40 simultaneous guesses, each on its own connection: exactly MAX_ATTEMPTS may reach the password check."""
    engine = create_engine(f"sqlite:///{tmp_path}/race.db", connect_args={"timeout": 30})
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA journal_mode=WAL"))
    Base.metadata.create_all(engine)
    barrier, allowed, errors = threading.Barrier(40), [], []

    def guess():
        barrier.wait()
        try:
            with Session(engine, expire_on_commit=False) as db:
                if lockout.begin_attempt(db, "login", EMAIL) == 0:
                    allowed.append(1)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=guess) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(allowed) == lockout.MAX_ATTEMPTS
