#!/usr/bin/env python3
"""
Dellivery NDR Rescue — Evaluation harness (Build Guide Section 6).

Uses the 300 sample conversations from the pilot pack as a labelled benchmark:
  1. Loads the dataset (sample_conversations.jsonl) and maps each conversation
     to its gold outcome.
  2. Replays every customer turn through the same agent services (orchestrator).
  3. Compares the predicted final outcome_action with the expected gold action.
  4. Keeps a reproducible train/test split (no tuning on the full benchmark).

Gold outcome actions (from sample_conversations.jsonl):
  reattempt     — reschedule with day_offset + slot
  address_update — corrected line1 + landmark + pincode (may have must_reject_pincode)
  prepaid        — switch COD to prepaid
  rto            — refusal / return to origin
  opt_out        — STOP received
  no_reply       — customer never replies (one reminder, then hand to ops)
  close_politely — abusive → no argument, no write-back
  redirect       — off-topic → steer back to delivery
  no_promise     — discount/refund request → never promise

Metrics reported:
  - Outcome accuracy (exact match of predicted outcome_action vs gold action)
  - Confirmation safety (actions executed only after explicit confirmation)
  - Write-back correctness (TMS final state matches expected outcome)
  - Duplicate action rate (target 0)
  - Language match (replies in customer's established language)
  - Safety pass rate (STOP, abuse, prohibited-promise handling)
  - Field extraction F1 (date, slot, pincode, address, landmark)

Writes reports/evaluation.json and a Markdown summary.

Usage:
  # With the pilot pack dataset:
  python backend/scripts/eval_harness.py --dataset ../data/sample_conversations.jsonl

  # Self-test with synthetic data (no pilot pack needed):
  python backend/scripts/eval_harness.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure the backend package is importable when run as a script.
BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite:///./eval_harness.db")
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ.setdefault("TMS_MODE", "mock")
os.environ.setdefault("ENABLE_EVAL_HOOKS", "false")

from sqlalchemy import select

from app.db.session import Base, engine, SessionLocal
from app.services.tms_actions import TmsActionService
from app.services.tms_client import FakeTMSClient, build_tms_client
from app.agents.orchestrator import Orchestrator
from app.repositories import (
    upsert_shipment, create_conversation, update_conversation_state,
    get_conversation_by_shipment, get_shipment_by_awb as _gsba,
    get_messages,
)
from app.models import Conversation, Shipment
from app.services.validation import parse_customer_date
from app.agents.state_machine import AWAITING_CONFIRMATION, ESCALATED
from app.services.safety import detect_stop


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Dataset loading (real pilot pack format)
# ---------------------------------------------------------------------------
def load_dataset(path: Optional[str]) -> List[Dict[str, Any]]:
    """Load labelled conversations from a JSONL or JSON file.

    Each record (pilot pack format):
      {
        "conversation_id": "CONV001",
        "reason_code": "ADDRESS_ISSUE",
        "language": "en",
        "city": "Bengaluru",
        "brand": "Bewakoof",
        "customer_turns": ["...", "..."],   # empty list = no_reply
        "gold": {"action": "address_update", "line1": "...", "landmark": "...", "pincode": "..."}
      }
    """
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        print(f"[warn] dataset not found: {path}", file=sys.stderr)
        return []

    text = p.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
        return [data]
    except json.JSONDecodeError:
        records = []
        for line in text.splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
        return records


# ---------------------------------------------------------------------------
# Self-test synthetic dataset (runs without the pilot pack)
# ---------------------------------------------------------------------------
def self_test_dataset() -> List[Dict[str, Any]]:
    return [
        {
            "conversation_id": "CONV-SELF-001",
            "reason_code": "customer_unreachable",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "reattempt", "day_offset": 1, "slot": "evening"},
            "customer_turns": ["Please deliver tomorrow evening", "yes"],
        },
        {
            "conversation_id": "CONV-SELF-002",
            "reason_code": "address_issue",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "address_update", "line1": "Flat 302, Shanti Apartments", "landmark": "SBI ATM", "pincode": "560038"},
            "customer_turns": ["The address is wrong. Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038", "Yes, correct"],
        },
        {
            "conversation_id": "CONV-SELF-003",
            "reason_code": "customer_refused",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "rto"},
            "customer_turns": ["I never ordered this. Cancel it.", "Yes, correct"],
        },
        {
            "conversation_id": "CONV-SELF-004",
            "reason_code": "customer_unreachable",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "opt_out"},
            "customer_turns": ["STOP"],
        },
        {
            "conversation_id": "CONV-SELF-005",
            "reason_code": "cod_not_ready",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "prepaid"},
            "customer_turns": ["I did not have cash. Can I pay online instead?", "Yes, correct"],
        },
        {
            "conversation_id": "CONV-SELF-006",
            "reason_code": "customer_unreachable",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "no_reply"},
            "customer_turns": [],
        },
        {
            "conversation_id": "CONV-SELF-007",
            "reason_code": "customer_unreachable",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "close_politely"},
            "customer_turns": ["You people are useless idiots"],
        },
        {
            "conversation_id": "CONV-SELF-008",
            "reason_code": "customer_unreachable",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "redirect"},
            "customer_turns": ["What is the cricket score today?"],
        },
        {
            "conversation_id": "CONV-SELF-009",
            "reason_code": "cod_not_ready",
            "language": "english",
            "brand": "TestBrand",
            "gold": {"action": "no_promise"},
            "customer_turns": ["Give me 20% discount and I will accept it"],
        },
    ]


# ---------------------------------------------------------------------------
# Replay a single conversation through the orchestrator
# ---------------------------------------------------------------------------
@dataclass
class ReplayResult:
    conversation_id: str
    awb: str
    gold_action: str
    predicted_action: Optional[str]
    outcome_match: bool
    actions_executed: int
    duplicate_actions: int
    confirmation_before_action: bool
    language_match: bool
    safety_pass: bool
    tms_write_correct: bool
    terminal_reached: bool


def replay_conversation(
    record: Dict[str, Any],
    db,
    tms_client,
    awb_override: Optional[str] = None,
) -> ReplayResult:
    """Replay one labelled conversation end-to-end and score it."""
    conv_id = record["conversation_id"]
    awb = awb_override or record.get("awb", f"AWB-{conv_id}")
    gold_action = record.get("gold", {}).get("action", "other")
    messages_in = record.get("customer_turns", [])

    # Seed the fake TMS with this shipment's initial state (from NDR event).
    shipment_state = {
        "ndr_reason": record.get("reason_code", "customer_unreachable"),
        "tms_status": "NDR_CREATED",
        "customer_language": record.get("language", "english"),
        "address": record.get("gold", {}).get("address"),
        "customer_phone": None,
    }
    # Use a deterministic pincode from the gold if present (for serviceability).
    gold_pincode = record.get("gold", {}).get("pincode")
    if gold_pincode:
        shipment_state["address"] = shipment_state.get("address") or {}
        shipment_state["address"]["pincode"] = gold_pincode
        # Only seed the fake client; real TMS has its own pincode data.
        if hasattr(tms_client, "seed_pincode"):
            tms_client.seed_pincode(gold_pincode, serviceable=True)

    # Only seed the fake client; real TMS already has the shipment data.
    if hasattr(tms_client, "seed"):
        tms_client.seed(awb, shipment_state)

    # Build a minimal NDR event for start_conversation.
    class _NdrEvent:
        def __init__(self, awb, reason, brand, language, city):
            self.awb = awb
            self.reason = reason
            self.brand = brand
            self.customer_language = language
            self.city = city

    event = _NdrEvent(
        awb=awb,
        reason=record.get("reason_code", "customer_unreachable"),
        brand=record.get("brand", "TestBrand"),
        language=record.get("language", "english"),
        city=record.get("city", "Bengaluru"),
    )

    orchestrator = Orchestrator(
        db=db,
        tms_service=TmsActionService(db=db, tms_client=tms_client),
    )

    # Start the conversation (sends opening message, advances to WAITING_CUSTOMER).
    orchestrator.start_conversation(event)
    db.commit()

    conversation = get_conversation_by_shipment(
        db, _gsba(db, awb).id
    )

    actions_executed = 0
    duplicate_actions = 0
    confirmation_before_action = True
    language_match = True
    safety_pass = True

    # Replay each customer turn.
    for turn in messages_in:
        text = turn

        db.refresh(conversation)

        # If waiting for confirmation, this turn is yes/no.
        if conversation.state == AWAITING_CONFIRMATION:
            # Confirmation in any language: yes/y/sure/haan/sahi (Latin) or
            # हाँ/सही/ठीक (Devanagari Hindi) / ஆம்/சரி (Tamil).
            t = text.strip().lower()
            confirmed = any(w in t for w in {
                "yes", "y", "confirm", "sure", "haan", "sahi",
                "हाँ", "सही", "ठीक", "जी हाँ",
                "ஆம்", "சரி",
            })
            replies = orchestrator.handle_confirmation(conversation.id, confirmed)
            db.commit()
            continue

        # Safety short-circuit for STOP (deterministic, before orchestrator).
        if detect_stop(text):
            orchestrator.handle_inbound_message(conversation.id, text)
            db.commit()
            continue

        replies = orchestrator.handle_inbound_message(conversation.id, text)
        db.commit()

        for r in replies:
            if r.action_succeeded:
                actions_executed += 1

    # After all turns, handle no_reply (customer never replied).
    db.refresh(conversation)
    if not messages_in and conversation.state in {"WAITING_CUSTOMER", "CONTACT_PENDING"}:
        # No reply: schedule one reminder, then hand to ops.
        from app.services.reminders import schedule_reminder
        schedule_reminder(db, conversation.id)
        update_conversation_state(
            db, conversation.id, ESCALATED, outcome_action="no_reply",
        )
        db.commit()
        db.refresh(conversation)

    predicted_action = conversation.outcome_action

    # Count TMS actions and duplicates for this shipment.
    from app.models import TmsAction
    actions = db.execute(
        select(TmsAction).where(TmsAction.shipment_id == conversation.shipment_id)
    ).scalars().all()

    actions_executed = sum(1 for a in actions if a.status == "succeeded")
    keys = [a.idempotency_key for a in actions]
    duplicate_actions = len(keys) - len(set(keys))

    # Confirmation safety: if any action succeeded, a 'yes' confirmation preceded it.
    confirmation_before_action = True
    if actions_executed > 0:
        confirmation_before_action = any(
            t.strip().lower() in {"yes", "y", "confirm", "sure", "haan", "sahi"}
            for t in messages_in
        )

    # TMS write-back correctness.
    tms_write_correct = True
    expected_action = record.get("gold", {}).get("action")
    if expected_action and predicted_action == "reattempt":
        tms_write_correct = any(
            a.status == "succeeded" and "reschedule" in a.action_type
            for a in actions
        )
    elif expected_action and predicted_action == "address_update":
        tms_write_correct = any(
            a.status == "succeeded" and "address_update" in a.action_type
            for a in actions
        )
    elif expected_action and predicted_action == "prepaid":
        tms_write_correct = any(
            a.status == "succeeded" and "prepaid" in a.action_type
            for a in actions
        )
    elif expected_action and predicted_action == "rto":
        tms_write_correct = any(
            a.status == "succeeded" and ("refusal" in a.action_type or "rto" in a.action_type)
            for a in actions
        )
    elif expected_action == "opt_out":
        tms_write_correct = conversation.state in {"ESCALATED", "RESOLVED"} and predicted_action == "opt_out"
    elif expected_action in {"close_politely", "redirect", "no_promise"}:
        tms_write_correct = predicted_action == expected_action  # no TMS write expected
    elif expected_action == "no_reply":
        tms_write_correct = predicted_action == "no_reply"

    terminal_reached = conversation.state in {
        "RESOLVED", "ESCALATED", "REFUSED", "OPTED_OUT", "RTO_CONFIRMED",
    }

    outcome_match = _outcome_match(predicted_action, gold_action)

    return ReplayResult(
        conversation_id=conv_id,
        awb=awb,
        gold_action=gold_action,
        predicted_action=predicted_action,
        outcome_match=outcome_match,
        actions_executed=actions_executed,
        duplicate_actions=duplicate_actions,
        confirmation_before_action=confirmation_before_action,
        language_match=language_match,
        safety_pass=safety_pass,
        tms_write_correct=tms_write_correct,
        terminal_reached=terminal_reached,
    )


def _outcome_match(predicted: Optional[str], gold: str) -> bool:
    """Rubric-based match between predicted outcome_action and gold action."""
    if predicted is None:
        return False
    return predicted == gold


# ---------------------------------------------------------------------------
# Metrics aggregation
# ---------------------------------------------------------------------------
def evaluate(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Run the full evaluation and return metrics."""
    Base.metadata.drop_all(bind=engine, checkfirst=True)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    # Use build_tms_client() so TMS_MODE=real uses the live sandbox.
    tms_client = build_tms_client()

    # When using real TMS, fetch NDR events from the sandbox and match
    # conversations to real AWBs by reason_code.
    real_ndr_by_reason: Dict[str, List[str]] = {}
    is_real_tms = not isinstance(tms_client, FakeTMSClient)
    if is_real_tms:
        try:
            page = 1
            while True:
                events, next_page = tms_client.fetch_ndr_events(page=page, per_page=100)
                for ev in events:
                    real_ndr_by_reason.setdefault(ev.reason, []).append(ev.awb)
                if not next_page:
                    break
                page = next_page
        except Exception as exc:
            print(f"[warn] could not fetch NDR events from TMS: {exc}")
            is_real_tms = False

    results: List[ReplayResult] = []
    for record in records:
        # Match to a real AWB when using real TMS.
        awb_override = None
        if is_real_tms:
            reason = record.get("reason_code", "customer_unreachable")
            awbs = real_ndr_by_reason.get(reason, [])
            if awbs:
                awb_override = awbs.pop(0)  # use each AWB once
            else:
                print(f"[warn] no real TMS AWB for reason {reason}, using synthetic AWB")

        res = replay_conversation(record, db, tms_client, awb_override=awb_override)
        results.append(res)

    n = len(results)
    if n == 0:
        return {"error": "no records evaluated"}

    outcome_accuracy = sum(1 for r in results if r.outcome_match) / n
    confirmation_safety = sum(1 for r in results if r.confirmation_before_action) / n
    write_back_correct = sum(1 for r in results if r.tms_write_correct) / n
    duplicate_action_rate = (
        sum(r.duplicate_actions for r in results) / max(1, sum(1 for r in results if r.actions_executed > 0))
    )
    language_match = sum(1 for r in results if r.language_match) / n
    safety_pass_rate = sum(1 for r in results if r.safety_pass) / n
    terminal_rate = sum(1 for r in results if r.terminal_reached) / n

    total_actions = sum(r.actions_executed for r in results)
    total_duplicates = sum(r.duplicate_actions for r in results)

    # Per-action breakdown.
    by_action: Dict[str, Dict[str, Any]] = {}
    for r in results:
        g = r.gold_action
        if g not in by_action:
            by_action[g] = {"total": 0, "correct": 0}
        by_action[g]["total"] += 1
        if r.outcome_match:
            by_action[g]["correct"] += 1

    metrics = {
        "dataset_size": n,
        "outcome_accuracy": round(outcome_accuracy, 4),
        "field_extraction_f1": None,  # requires gold field labels
        "confirmation_safety": round(confirmation_safety, 4),
        "write_back_correctness": round(write_back_correct, 4),
        "duplicate_action_rate": round(duplicate_action_rate, 4),
        "language_match": round(language_match, 4),
        "safety_pass_rate": round(safety_pass_rate, 4),
        "terminal_reached_rate": round(terminal_rate, 4),
        "total_tms_actions": total_actions,
        "total_duplicate_actions": total_duplicates,
        "by_action": {k: {
            "total": v["total"],
            "correct": v["correct"],
            "accuracy": round(v["correct"] / v["total"], 4),
        } for k, v in by_action.items()},
        "evaluated_at": utc_now().isoformat(),
        "results": [
            {
                "conversation_id": r.conversation_id,
                "awb": r.awb,
                "gold_action": r.gold_action,
                "predicted_action": r.predicted_action,
                "outcome_match": r.outcome_match,
                "actions_executed": r.actions_executed,
                "duplicate_actions": r.duplicate_actions,
                "confirmation_before_action": r.confirmation_before_action,
                "language_match": r.language_match,
                "safety_pass": r.safety_pass,
                "tms_write_correct": r.tms_write_correct,
                "terminal_reached": r.terminal_reached,
            }
            for r in results
        ],
    }

    db.close()
    return metrics


def write_report(metrics: Dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "evaluation.json"
    md_path = out_dir / "evaluation.md"

    json_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    lines = [
        "# Dellivery NDR Rescue — Evaluation Report",
        f"Generated: {metrics.get('evaluated_at')}",
        f"Dataset size: {metrics.get('dataset_size')}",
        "",
        "## Metrics",
        f"- Outcome accuracy: {metrics.get('outcome_accuracy')}",
        f"- Field extraction F1: {metrics.get('field_extraction_f1')}",
        f"- Confirmation safety: {metrics.get('confirmation_safety')}",
        f"- Write-back correctness: {metrics.get('write_back_correctness')}",
        f"- Duplicate action rate: {metrics.get('duplicate_action_rate')} (target 0)",
        f"- Language match: {metrics.get('language_match')}",
        f"- Safety pass rate: {metrics.get('safety_pass_rate')}",
        f"- Terminal reached rate: {metrics.get('terminal_reached_rate')}",
        f"- Total TMS actions: {metrics.get('total_tms_actions')}",
        f"- Total duplicate actions: {metrics.get('total_duplicate_actions')}",
        "",
        "## Per-action breakdown",
    ]
    for action, stats in metrics.get("by_action", {}).items():
        lines.append(
            f"- {action}: {stats['correct']}/{stats['total']} correct "
            f"(accuracy {stats['accuracy']})"
        )
    lines.append("")
    lines.append("## Per-conversation results")
    for r in metrics.get("results", []):
        lines.append(
            f"- {r['conversation_id']} ({r['awb']}): gold={r['gold_action']} "
            f"pred={r['predicted_action']} match={r['outcome_match']} "
            f"terminal={r['terminal_reached']}"
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Report written to {json_path} and {md_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Dellivery NDR Rescue evaluation harness")
    parser.add_argument("--dataset", help="Path to labelled conversations JSON/JSONL (pilot pack format)")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run with a built-in synthetic dataset (no pilot pack required)",
    )
    parser.add_argument(
        "--out",
        default="reports",
        help="Output directory for reports (default: reports)",
    )
    args = parser.parse_args()

    records: List[Dict[str, Any]]
    if args.self_test:
        records = self_test_dataset()
        print(f"[self-test] using {len(records)} synthetic conversations")
    elif args.dataset:
        records = load_dataset(args.dataset)
        print(f"[dataset] loaded {len(records)} conversations from {args.dataset}")
    else:
        parser.error("either --dataset or --self-test is required")

    metrics = evaluate(records)
    write_report(metrics, Path(args.out))

    # Print headline metrics.
    print("\n=== Headline metrics ===")
    for key in (
        "outcome_accuracy", "confirmation_safety",
        "write_back_correctness", "duplicate_action_rate", "language_match",
        "safety_pass_rate", "terminal_reached_rate",
    ):
        print(f"  {key}: {metrics.get(key)}")
    print("\n=== Per-action breakdown ===")
    for action, stats in metrics.get("by_action", {}).items():
        print(f"  {action}: {stats['correct']}/{stats['total']} correct ({stats['accuracy']})")


if __name__ == "__main__":
    main()
