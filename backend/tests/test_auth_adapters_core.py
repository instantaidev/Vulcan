import pytest

from app.auth.adapters.argon2_hasher import Argon2PasswordHasher
from app.auth.adapters.memory_rate_limiter import InMemoryRateLimiter
from app.auth.clock import SystemClock
from tests.fakes import FakeClock


@pytest.fixture(scope="module")
def hasher():
    return Argon2PasswordHasher(memory_kib=1024, time_cost=1)  # light parameters keep the tests fast


def test_hash_verify_and_salting(hasher):
    h1, h2 = hasher.hash("correct horse battery"), hasher.hash("correct horse battery")
    assert h1 != h2 and h1.startswith("$argon2id$")
    assert hasher.verify(h1, "correct horse battery")
    assert not hasher.verify(h1, "wrong password here")
    assert not hasher.verify("not-a-hash", "anything")


def test_needs_rehash_when_parameters_are_weaker(hasher):
    weak = Argon2PasswordHasher(memory_kib=512, time_cost=1).hash("pw-for-rehash-test")
    assert hasher.needs_rehash(weak)
    assert not hasher.needs_rehash(hasher.hash("pw-for-rehash-test"))
    assert hasher.needs_rehash("garbage")


def test_rate_limiter_windows_and_locks():
    clock = FakeClock()
    rl = InMemoryRateLimiter(clock)
    assert [rl.hit("k", 60) for _ in range(3)] == [1, 2, 3]
    clock.advance(30)
    assert rl.hit("k", 60) == 4
    clock.advance(31)  # the first three have left the window
    assert rl.count("k", 60) == 1
    assert rl.count("other", 60) == 0

    assert rl.retry_after("k") == 0
    rl.lock("k", 900)
    clock.advance(100)
    assert rl.retry_after("k") == 800
    clock.advance(700)
    assert rl.retry_after("k") == 100
    clock.advance(100)
    assert rl.retry_after("k") == 0
    rl.lock("k", 10)
    rl.reset("k")
    assert rl.retry_after("k") == 0 and rl.count("k", 60) == 0


def test_retry_after_rounds_up():
    clock = FakeClock()
    rl = InMemoryRateLimiter(clock)
    rl.lock("k", 20)
    clock.advance(10.2)
    assert rl.retry_after("k") == 10


def test_clocks():
    assert abs(SystemClock().now() - __import__("time").time()) < 1
    c = FakeClock(100)
    c.advance(5)
    assert c.now() == 105
