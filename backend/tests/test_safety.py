"""Unit tests for safety controls (STOP, abuse, prohibited promises)."""
from app.services.safety import (
    evaluate_safety, detect_stop, contains_abuse, contains_prohibited_promise,
    guard_agent_reply,
)


def test_stop_detection_case_insensitive():
    assert detect_stop("STOP") is True
    assert detect_stop("stop") is True
    assert detect_stop("Stop") is True
    assert detect_stop("  STOP  ") is True
    assert detect_stop("STOP.") is True
    assert detect_stop("hello") is False


def test_stop_short_circuits():
    verdict = evaluate_safety("STOP")
    assert verdict.is_stop is True
    assert verdict.safe_reply is not None


def test_abuse_detection():
    assert contains_abuse("you are an idiot") is True
    assert contains_abuse("this is a scam") is True
    assert contains_abuse("where is my order") is False


def test_prohibited_promise_detection():
    assert contains_prohibited_promise("give me a refund") is True
    assert contains_prohibited_promise("i want a discount") is True
    assert contains_prohibited_promise("reschedule my delivery") is False


def test_guard_agent_reply_replaces_promises():
    reply = "I will refund your money and guarantee delivery by 5pm."
    safe = guard_agent_reply(reply)
    # The promise must be gone: no commitment to refund, no guarantee, no time.
    assert "i will refund" not in safe.lower()
    assert "guarantee" not in safe.lower()
    assert "by 5pm" not in safe.lower()
    # A constructive alternative is offered instead.
    assert "reschedule" in safe.lower()


def test_normal_message_passes_safety():
    verdict = evaluate_safety("I want delivery tomorrow evening")
    assert verdict.is_stop is False
    assert verdict.is_abusive is False
    assert verdict.contains_prohibited_promise is False
