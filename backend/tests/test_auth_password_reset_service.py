import time

import pytest

from app.auth.services.common import InvalidCredentials
from app.auth.services.password_reset_service import (OtpExpired, OtpInvalid, OtpLocked, PasswordMismatch,
                                                      PasswordRejected, PasswordResetService, PasswordReused,
                                                      ResetTokenInvalid, TooManyRequests)
from tests.auth_helpers import GOOD_PASSWORD, make_kit

NEW_PASSWORD = "a brand new passphrase for tests"


def build(**overrides):
    kit = make_kit(**{"forgot_min_seconds": 0, **overrides})
    kit.reset = PasswordResetService(kit.store.users, kit.store.otp, kit.sessions, kit.limiter, kit.hasher, kit.policy,
                                     kit.channel, kit.auditor, kit.clock, kit.settings,
                                     clear_lockout=kit.login.clear_lockout, sleep=lambda s: None)
    kit.add_user()
    return kit


def wrong(code):
    return "000000" if code != "000000" else "111111"


def test_code_is_sent_once_to_the_right_person_with_ttl():
    kit = build()
    kit.reset.forgot(" Maya@Example.com ", ip="1.1.1.1")
    assert len(kit.channel.sent) == 1
    msg = kit.channel.sent[0]
    assert msg["recipient"].email == "maya@example.com" and msg["purpose"] == "password_reset" and msg["ttl"] == 600
    assert len(msg["code"]) == 6 and msg["code"].isdigit()


def test_unknown_and_disabled_accounts_send_nothing():
    kit = build()
    kit.add_user(email="off@example.com", id="off", disabled=True)
    kit.reset.forgot("nobody@example.com")
    kit.reset.forgot("off@example.com")
    assert kit.channel.sent == []


def test_forgot_does_not_touch_the_account():
    kit = build()
    token = kit.login.login("maya@example.com", GOOD_PASSWORD, False).token
    before = kit.store.users.get_by_email("maya@example.com")
    kit.reset.forgot("maya@example.com")
    after = kit.store.users.get_by_email("maya@example.com")
    assert after == before and kit.sessions.resolve(token).user_id == before.id  # asking for a code ends nothing


def test_only_hmac_is_stored_and_leading_zeros_work():
    kit = build()
    user = kit.store.users.get_by_email("maya@example.com")
    codes = []
    for _ in range(60):
        kit.reset._issue(user, None)
        codes.append(kit.channel.last_code())
    assert any(c.startswith("0") and len(c) == 6 for c in codes)
    dump = kit.store.dump_text()
    assert not any(f"'{c}'" in dump for c in codes)
    assert len(kit.store.otp.active_challenge_for_user("maya").code_hmac) == 64


def test_newest_code_wins():
    kit = build()
    kit.reset.forgot("maya@example.com")
    first = kit.channel.last_code()
    kit.clock.advance(31)
    kit.reset.forgot("maya@example.com")
    second = kit.channel.last_code()
    while first == second:  # astronomically unlikely, but keep the test deterministic
        kit.clock.advance(31)
        kit.reset.forgot("maya@example.com")
        second = kit.channel.last_code()
    with pytest.raises(OtpInvalid):
        kit.reset.verify("maya@example.com", first)
    assert kit.reset.verify("maya@example.com", second)


def test_expiry_after_ten_minutes():
    kit = build()
    kit.reset.forgot("maya@example.com")
    code = kit.channel.last_code()
    kit.clock.advance(601)
    with pytest.raises(OtpExpired):
        kit.reset.verify("maya@example.com", code)


def test_correct_code_returns_token_and_cannot_be_reused():
    kit = build()
    kit.reset.forgot("maya@example.com")
    code = kit.channel.last_code()
    token = kit.reset.verify("maya@example.com", code)
    assert token and len(token) >= 40
    with pytest.raises(OtpInvalid):
        kit.reset.verify("maya@example.com", code)


def test_wrong_codes_count_down_then_lock_even_for_the_right_code():
    kit = build()
    kit.reset.forgot("maya@example.com")
    code = kit.channel.last_code()
    lefts = []
    for _ in range(5):
        with pytest.raises(OtpInvalid) as e:
            kit.reset.verify("maya@example.com", wrong(code))
        lefts.append(e.value.extra["attemptsLeft"])
    assert lefts == [4, 3, 2, 1, 0]
    with pytest.raises(OtpLocked):
        kit.reset.verify("maya@example.com", code)


def test_malformed_codes_are_wrong_codes():
    kit = build()
    kit.reset.forgot("maya@example.com")
    for bad in ["", "12345", "1234567", "abcdef", "١٢٣٤٥٦"]:
        with pytest.raises(OtpInvalid):
            kit.reset.verify("maya@example.com", bad)


def test_unknown_email_looks_like_a_known_one_with_wrong_codes():
    kit = build()
    kit.reset.forgot("maya@example.com")
    kit.reset.forgot("ghost@example.com")
    real, fake = [], []
    for _ in range(6):
        for email, out in (("maya@example.com", real), ("ghost@example.com", fake)):
            try:
                kit.reset.verify(email, "000000" if kit.channel.last_code() != "000000" else "111111")
            except OtpInvalid as e:
                out.append((e.code, e.status, e.message, e.extra["attemptsLeft"]))
            except OtpLocked as e:
                out.append((e.code, e.status, e.message, None))
    assert real == fake


def test_unknown_email_that_would_have_expired_looks_expired():
    kit = build()
    kit.reset.forgot("maya@example.com")
    kit.reset.forgot("ghost@example.com")
    kit.clock.advance(601)
    with pytest.raises(OtpExpired):
        kit.reset.verify("maya@example.com", "000000")
    with pytest.raises(OtpExpired):
        kit.reset.verify("ghost@example.com", "000000")


def test_cooldown_and_hourly_caps():
    kit = build()
    kit.reset.forgot("maya@example.com")
    kit.clock.advance(10)
    with pytest.raises(TooManyRequests) as e:
        kit.reset.resend("maya@example.com")
    assert e.value.status == 429 and e.value.retry_after == 20
    for _ in range(4):
        kit.clock.advance(31)
        kit.reset.resend("maya@example.com")
    assert len(kit.channel.sent) == 5
    kit.clock.advance(31)
    with pytest.raises(TooManyRequests):
        kit.reset.resend("maya@example.com")
    assert len(kit.channel.sent) == 5  # nothing sent
    kit.clock.advance(3600)
    kit.reset.resend("maya@example.com")
    assert len(kit.channel.sent) == 6


def test_caps_apply_to_unknown_emails_identically():
    kit = build()
    for _ in range(5):
        kit.reset.forgot("ghost@example.com")
        kit.clock.advance(31)
    with pytest.raises(TooManyRequests):
        kit.reset.forgot("ghost@example.com")


def test_per_ip_cap():
    kit = build()
    for i in range(10):
        kit.reset.forgot(f"user{i}@example.com", ip="8.8.8.8")
    with pytest.raises(TooManyRequests):
        kit.reset.forgot("another@example.com", ip="8.8.8.8")
    kit.reset.forgot("another@example.com", ip="8.8.4.4")


def token_for(kit, email="maya@example.com"):
    kit.reset.forgot(email)
    return kit.reset.verify(email, kit.channel.last_code())


def test_full_reset_revokes_sessions_clears_lockout_notifies_and_does_not_login():
    kit = build()
    t1 = kit.login.login("maya@example.com", GOOD_PASSWORD, False).token
    t2 = kit.login.login("maya@example.com", GOOD_PASSWORD, True).token
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            kit.login.login("maya@example.com", "wrong wrong wrong", False)
    token = token_for(kit)
    kit.reset.reset(token, NEW_PASSWORD, NEW_PASSWORD)

    for t in (t1, t2):
        with pytest.raises(Exception):
            kit.sessions.resolve(t)
    with pytest.raises(InvalidCredentials):
        kit.login.login("maya@example.com", GOOD_PASSWORD, False)  # old password dead
    assert kit.login.login("maya@example.com", NEW_PASSWORD, False).token  # lockout cleared
    notices = kit.channel.notices()
    assert len(notices) == 1 and NEW_PASSWORD not in repr(notices) and notices[0]["code"] == ""
    assert kit.store.otp.active_challenge_for_user("maya") is None


def test_reset_token_single_use_and_wrong_or_expired():
    kit = build()
    token = token_for(kit)
    kit.reset.reset(token, NEW_PASSWORD, NEW_PASSWORD)
    with pytest.raises(ResetTokenInvalid):
        kit.reset.reset(token, "another passphrase entirely", "another passphrase entirely")
    with pytest.raises(ResetTokenInvalid):
        kit.reset.reset("made-up-token", NEW_PASSWORD, NEW_PASSWORD)
    kit2 = build()
    old = token_for(kit2)
    kit2.clock.advance(601)
    with pytest.raises(ResetTokenInvalid):
        kit2.reset.reset(old, NEW_PASSWORD, NEW_PASSWORD)


def test_reset_token_stored_as_hash_only():
    kit = build()
    token = token_for(kit)
    assert token not in kit.store.dump_text()


def test_policy_mismatch_and_reuse_errors_keep_the_token_usable():
    kit = build()
    token = token_for(kit)
    with pytest.raises(PasswordMismatch):
        kit.reset.reset(token, NEW_PASSWORD, NEW_PASSWORD + "!")
    for weak in ["Password123", "short", "maya-is-the-best-user"]:
        with pytest.raises(PasswordRejected) as e:
            kit.reset.reset(token, weak, weak)
        assert e.value.code == "password_policy" and e.value.message
    with pytest.raises(PasswordReused) as e:
        kit.reset.reset(token, GOOD_PASSWORD, GOOD_PASSWORD)
    assert e.value.code == "password_reused"
    kit.reset.reset(token, NEW_PASSWORD, NEW_PASSWORD)  # token still good


def test_reuse_of_last_five_but_not_older():
    kit = build()
    passwords = [f"history passphrase number {w}" for w in "abcdef"]
    def fresh_token():
        kit.clock.advance(3601)  # clears the cooldown and hourly caps between resets
        return token_for(kit)

    for pw in passwords:
        kit.reset.reset(fresh_token(), pw, pw)
    # history now holds the current password plus the previous ones; the newest five are blocked
    for blocked in passwords[1:]:
        with pytest.raises(PasswordReused):
            kit.reset.reset(fresh_token(), blocked, blocked)
    kit.reset.reset(fresh_token(), passwords[0], passwords[0])  # oldest has aged out of the last five


def test_long_passphrase_with_spaces_accepted():
    kit = build()
    phrase = "the quick brown fox jumps over lazy dogs"
    assert len(phrase) >= 40 - 1
    kit.reset.reset(token_for(kit), phrase, phrase)


def test_invited_user_without_password_uses_the_same_flow():
    kit = build()
    kit.add_user(email="new@example.com", id="new", password=None)
    with pytest.raises(InvalidCredentials):
        kit.login.login("new@example.com", "anything at all here", False)
    phrase = "purple walrus drives a tractor"
    kit.reset.reset(token_for(kit, "new@example.com"), phrase, phrase)
    assert kit.login.login("new@example.com", phrase, False).user.id == "new"


def test_delivery_failure_is_swallowed_and_audited_without_the_code():
    kit = build()
    kit.channel.fail = "smtp down"
    kit.reset.forgot("maya@example.com")  # does not raise
    events = [e for e in kit.store.audit.list() if e.event == "otp_send_failed"]
    assert len(events) == 1 and events[0].detail["reason"] == "smtp down"


def test_channel_exception_is_swallowed():
    kit = build()

    class Boom:
        name = "boom"

        def send(self, *a, **k):
            raise RuntimeError("kaput")

    kit.reset._channel = Boom()
    kit.reset.forgot("maya@example.com")
    assert [e.event for e in kit.store.audit.list()][:1] == ["otp_send_failed"]


def test_audit_trail_has_events_and_no_secrets():
    kit = build()
    token = token_for(kit)
    code = kit.channel.last_code()
    kit.reset.reset(token, NEW_PASSWORD, NEW_PASSWORD)
    events = {e.event for e in kit.store.audit.list(100)}
    assert {"otp_requested", "otp_sent", "otp_verified", "password_changed"} <= events
    dump = kit.store.dump_text()
    assert NEW_PASSWORD not in dump and token not in dump and f"'{code}'" not in dump


def test_forgot_takes_at_least_the_minimum_time_for_real_and_unknown_accounts():
    kit = build(forgot_min_seconds=0.2)
    kit.reset._sleep = time.sleep
    durations = []
    for email in ("ghost@example.com", "maya@example.com"):
        start = time.perf_counter()
        kit.reset.forgot(email)
        durations.append(time.perf_counter() - start)
    assert min(durations) >= 0.2 and abs(durations[0] - durations[1]) < 0.1
