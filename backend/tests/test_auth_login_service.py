import pytest

from app.auth.services.common import InvalidCredentials, TooManyAttempts
from tests.auth_helpers import GOOD_PASSWORD, make_kit


def attempt(kit, email="maya@example.com", password=GOOD_PASSWORD, ip="1.1.1.1", remember=False):
    return kit.login.login(email, password, remember, ip=ip)


def test_success_creates_session_and_audits():
    kit = make_kit()
    user = kit.add_user()
    result = attempt(kit)
    assert result.user.id == user.id and kit.sessions.resolve(result.token).user_id == user.id
    assert kit.store.audit.list()[0].event == "login_success"


def test_employee_and_management_users_both_sign_in_without_choosing_an_audience():
    kit = make_kit()
    kit.add_user(email="m@example.com", id="m")
    kit.add_user(email="s@example.com", id="s", persona="staff")
    assert attempt(kit, email="m@example.com").user.id == "m"
    assert attempt(kit, email="s@example.com").user.id == "s"


def test_email_is_trimmed_and_case_insensitive():
    kit = make_kit()
    kit.add_user()
    assert attempt(kit, email="  MAYA@Example.COM ").user.email == "maya@example.com"


@pytest.mark.parametrize("case", ["unknown", "wrong_password", "disabled", "no_password", "missing_persona"])
def test_every_credential_failure_is_the_same_generic_error(case):
    kit = make_kit()
    kit.add_user(email="a@example.com", disabled=(case == "disabled"))
    kit.add_user(email="np@example.com", id="np", password=None)
    kit.add_user(email="g@example.com", id="g", persona="ghost")
    args = {
        "unknown": dict(email="nobody@example.com"),
        "wrong_password": dict(email="a@example.com", password="not the password"),
        "disabled": dict(email="a@example.com"),
        "no_password": dict(email="np@example.com"),
        "missing_persona": dict(email="g@example.com"),
    }[case]
    with pytest.raises(InvalidCredentials) as e:
        attempt(kit, **args)
    assert e.value.status == 401 and e.value.body() == {"code": "invalid_credentials", "message": "Invalid email or password."}


def test_lockout_after_five_failures_even_with_correct_password():
    kit = make_kit()
    kit.add_user()
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    with pytest.raises(TooManyAttempts) as e:
        attempt(kit)  # correct password, still locked
    assert e.value.status == 429 and e.value.retry_after == 900


def test_unknown_emails_lock_too():
    kit = make_kit()
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            attempt(kit, email="ghost@example.com")
    with pytest.raises(TooManyAttempts):
        attempt(kit, email="ghost@example.com")


def test_lock_expires_and_success_resets_counter():
    kit = make_kit()
    kit.add_user()
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    kit.clock.advance(15 * 60 + 1)
    attempt(kit)  # lock over
    for _ in range(4):  # counter was cleared by the success: four more failures do not lock
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    attempt(kit)


def test_failures_outside_the_window_do_not_add_up():
    kit = make_kit()
    kit.add_user()
    for _ in range(4):
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    kit.clock.advance(16 * 60)
    with pytest.raises(InvalidCredentials):
        attempt(kit, password="wrong wrong wrong")
    attempt(kit)


def test_clear_lockout():
    kit = make_kit()
    kit.add_user()
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    kit.login.clear_lockout(" MAYA@example.com")
    attempt(kit)


def test_ip_lockout_after_many_failures_across_emails():
    kit = make_kit()
    for i in range(20):
        with pytest.raises(InvalidCredentials):
            attempt(kit, email=f"u{i}@example.com", ip="9.9.9.9")
    with pytest.raises(TooManyAttempts):
        attempt(kit, email="fresh@example.com", ip="9.9.9.9")


def test_rehash_on_login_when_parameters_are_stronger():
    from app.auth.adapters.argon2_hasher import Argon2PasswordHasher
    kit = make_kit()
    kit.add_user()
    user = kit.store.users.get_by_email("maya@example.com")
    user.password_hash = Argon2PasswordHasher(memory_kib=512, time_cost=1).hash(GOOD_PASSWORD)
    kit.store.users.update(user)
    old = user.password_hash
    attempt(kit)
    new = kit.store.users.get_by_email("maya@example.com").password_hash
    assert new != old and kit.hasher.verify(new, GOOD_PASSWORD)


def test_audit_never_contains_the_password_or_raw_email():
    kit = make_kit()
    with pytest.raises(InvalidCredentials):
        attempt(kit, email="secret.person@example.com", password="hunter2-hunter2-hunter2")
    dump = kit.store.dump_text()
    assert "hunter2" not in dump and "secret.person" not in dump


def test_lockout_cleared_from_another_process_is_honoured_once():
    kit = make_kit()
    kit.add_user()
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    with pytest.raises(TooManyAttempts):
        attempt(kit)
    kit.clock.advance(5)
    kit.store.users.mark_lockout_cleared("maya@example.com", kit.clock.now())  # what the CLI does
    attempt(kit)
    for _ in range(5):  # a later lockout is not cancelled by the old marker
        with pytest.raises(InvalidCredentials):
            attempt(kit, password="wrong wrong wrong")
    with pytest.raises(TooManyAttempts):
        attempt(kit)
