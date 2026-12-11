"""Pure-Python tests (no FastAPI needed): python -m pytest tests/test_rate_limit.py"""
import importlib.util
import pathlib
import sys

_p = pathlib.Path(__file__).resolve().parents[1] / "backend" / "app" / "core" / "rate_limit.py"
_spec = importlib.util.spec_from_file_location("rate_limit", _p)
rl = importlib.util.module_from_spec(_spec)
sys.modules["rate_limit"] = rl
_spec.loader.exec_module(rl)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_blocks_after_limit_and_recovers():
    clk = FakeClock()
    lim = rl.SlidingWindowLimiter(limit=3, window_seconds=60, clock=clk)
    for _ in range(3):
        lim.check_and_hit("k")
    try:
        lim.check_and_hit("k")
        assert False, "should have raised"
    except rl.RateLimitExceeded as e:
        assert 1 <= e.retry_after <= 61
    clk.t += 61
    lim.check_and_hit("k")  # window passed


def test_failure_counter_check_does_not_record():
    clk = FakeClock()
    lim = rl.SlidingWindowLimiter(limit=2, window_seconds=60, clock=clk)
    for _ in range(10):
        lim.check("x")  # peeking never blocks
    lim.hit("x"); lim.hit("x")
    try:
        lim.check("x"); assert False
    except rl.RateLimitExceeded:
        pass
    lim.reset("x")
    lim.check("x")


def test_keys_are_independent_and_gc_bounds_memory():
    clk = FakeClock()
    lim = rl.SlidingWindowLimiter(limit=1, window_seconds=60, max_keys=100, clock=clk)
    for i in range(1000):
        lim.hit(f"k{i}")
        clk.t += 0.001
    assert len(lim._events) <= 120
    lim.check("never-seen")


def test_client_ip_ignores_spoofed_left_entries():
    # one trusted proxy appended the real client address on the right
    assert rl.extract_client_ip("6.6.6.6, 203.0.113.9", "10.0.0.1", 1) == "203.0.113.9"
    # two trusted hops (e.g. CDN + platform proxy)
    assert rl.extract_client_ip("6.6.6.6, 203.0.113.9, 172.64.1.1", "10.0.0.1", 2) == "203.0.113.9"
    # header shorter than hop count, or hops disabled -> TCP peer
    assert rl.extract_client_ip("203.0.113.9", "10.0.0.1", 2) == "10.0.0.1"
    assert rl.extract_client_ip("6.6.6.6", "10.0.0.1", 0) == "10.0.0.1"
    # garbage in the header never crashes or gets trusted
    assert rl.extract_client_ip("not-an-ip", "10.0.0.1", 1) == "10.0.0.1"
    assert rl.extract_client_ip(None, None, 1) == "unknown"
    assert rl.extract_client_ip("2001:db8::1", "10.0.0.1", 1) == "2001:db8::1"


def test_ipv6_clients_are_limited_per_slash64_not_per_address():
    key = rl.limiter_key_for_ip
    a = "2401:4900:1c70:b7c5:8c59:5364:9f04:57ba"
    b = "2401:4900:1c70:b7c5:1111:2222:3333:4444"   # same /64, different address
    c = "2401:4900:1c70:b7c6:8c59:5364:9f04:57ba"   # next /64
    assert key(a) == key(b) == "2401:4900:1c70:b7c5::/64"
    assert key(c) != key(a)
    assert key("203.0.113.9") == "203.0.113.9"               # IPv4 unchanged
    assert key("::ffff:203.0.113.9") == "203.0.113.9"        # IPv4-mapped counts as IPv4
    assert key("not-an-ip") == "not-an-ip" and key("unknown") == "unknown"

    # and the limiter really cannot be reset by rotating addresses inside one /64
    lim = rl.SlidingWindowLimiter(limit=3, window_seconds=60)
    for host in range(3):
        lim.hit(key(f"2401:4900:1c70:b7c5::{host + 1}"))
    try:
        lim.check(key("2401:4900:1c70:b7c5:dead:beef:0:1"))
        assert False, "a fresh address in the same /64 must share the budget"
    except rl.RateLimitExceeded:
        pass


def test_forwarded_for_is_safe_to_log():
    f = rl.sanitize_forwarded_for
    assert f(None) == "-" and f("") == "-"
    assert f("1.2.3.4, 203.0.113.9,  172.70.1.2") == "1.2.3.4, 203.0.113.9, 172.70.1.2"
    assert f("2001:db8::1, 10.0.0.1") == "2001:db8::1, 10.0.0.1"
    # log-forging attempts lose every character that is not part of an IP list (no quotes, newlines, '=' or '<')
    for attempt in ('1.2.3.4"\nevent=login_ok ip=9.9.9.9', '1.2.3.4" extra=1 <script>alert(1)</script>'):
        cleaned = f(attempt)
        assert all(ch not in cleaned for ch in '"\n\r=<>/()'), cleaned
    assert len(f("1," * 500)) <= 203 and f("1," * 500).endswith("...")
