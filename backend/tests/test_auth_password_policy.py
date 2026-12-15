import pytest

from app.auth.adapters.argon2_hasher import Argon2PasswordHasher
from app.auth.services.password_policy import PasswordPolicy, common_passwords

EMAIL = "maya.chen@example.com"


@pytest.fixture(scope="module")
def hasher():
    return Argon2PasswordHasher(memory_kib=1024, time_cost=1)


@pytest.fixture(scope="module")
def policy(hasher):
    return PasswordPolicy(hasher)


def test_list_has_ten_thousand_entries():
    assert len(common_passwords()) >= 9_900


@pytest.mark.parametrize("pw", ["Password123", "short", "a" * 11])
def test_too_short(policy, pw):
    v = policy.check(pw, EMAIL)
    assert v and v.rule == "length" and "12" in v.message


def test_too_long(policy):
    assert policy.check("x1y2" * 40, EMAIL).rule == "length"


def test_common_password_rejected_even_with_suffix(policy):
    assert policy.check("password1234567", EMAIL).rule == "common"
    assert policy.check("iloveyou12345", EMAIL).rule == "common"


def test_email_local_part_rejected(policy):
    v = policy.check("Maya.Chen-is-here-today", EMAIL)
    assert v and v.rule == "email"


def test_short_local_part_not_enforced(policy):
    assert policy.check("zebra-lamp-orbit-seven", "ab@example.com") is None


def test_long_passphrase_with_spaces_accepted(policy):
    assert policy.check("correct horse battery staple paperclip tulips", EMAIL) is None


def test_reuse_of_current_and_last_five(policy, hasher):
    old = [hasher.hash(f"old password number {i}") for i in range(6)]
    current = old[0]
    assert policy.check("old password number 0", EMAIL, current_hash=current, previous_hashes=old).code == "password_reused"
    assert policy.check("old password number 4", EMAIL, current_hash=current, previous_hashes=old).code == "password_reused"
    # the sixth entry is outside the window of five
    assert policy.check("old password number 5", EMAIL, current_hash=current, previous_hashes=old) is None
    assert policy.check("brand new passphrase here", EMAIL, current_hash=current, previous_hashes=old) is None
