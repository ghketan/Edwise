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
