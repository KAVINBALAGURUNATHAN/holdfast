"""Evidence-required submissions and the stricter evidence rule in both referee engines (no network)."""
import json

import pytest

from app.agents import referee_agent
from app.services import evidence as ev
from tests.conftest import fund

# ---------------- submission gate ----------------


def test_notes_only_without_link_or_file_is_rejected(client, seeded):
    m1 = seeded["milestones"][0]
    fund(client, m1["id"])
    r = client.post(f"/api/milestones/{m1['id']}/submit", data={"notes": "All done, delivered as requested."})
    assert r.status_code == 400
    assert r.json()["detail"].startswith("Add evidence")
    # Nothing was stored and the milestone did not move.
    assert client.get(f"/api/milestones/{m1['id']}/submissions").json() == []
    assert client.get(f"/api/contracts/{seeded['id']}").json()["milestones"][0]["status"] == "funded"


def test_notes_with_a_link_are_accepted(client, seeded):
    m1 = seeded["milestones"][0]
    r = client.post(f"/api/milestones/{m1['id']}/submit",
                    data={"notes": "Prototype: https://figma.com/proto/sharma-organics"})
    assert r.status_code == 200, r.text


def test_malformed_evidence_field_is_rejected(client, seeded):
    m1 = seeded["milestones"][0]
    for bad in ("not json", '{"1": "x"}', "[1, 2]"):
        r = client.post(f"/api/milestones/{m1['id']}/submit", data={"notes": "x", "evidence": bad})
        assert r.status_code == 400, bad
        assert "JSON list" in r.json()["detail"]


def test_blank_evidence_items_do_not_count(client, seeded):
    m1 = seeded["milestones"][0]
    r = client.post(f"/api/milestones/{m1['id']}/submit", data={"notes": "done", "evidence": '["", "  "]'})
    assert r.status_code == 400


def test_per_criterion_evidence_is_stored_and_sent_to_referee(client, ctx, seeded, monkeypatch):
    m1 = seeded["milestones"][0]
    seen = {}
    real = referee_agent.heuristic_referee

    def spy(criteria, text):
        seen["criteria"], seen["text"] = criteria, text
        return real(criteria, text)

    monkeypatch.setattr(referee_agent, "heuristic_referee", spy)
    items = ["https://figma.com/proto/sharma-organics (5 pages)", "", "Hex codes in brand_check.pdf"]
    r = client.post(f"/api/milestones/{m1['id']}/submit",
                    data={"notes": "Round one delivered.", "evidence": json.dumps(items)})
    assert r.status_code == 200, r.text
    notes = r.json()["notes"]
    assert notes.startswith("Round one delivered.")
    assert ev.EVIDENCE_HEADER in notes
    assert "[Criterion 1] https://figma.com/proto/sharma-organics (5 pages)" in notes
    assert "[Criterion 3] Hex codes in brand_check.pdf" in notes
    assert "[Criterion 2]" not in notes  # blank items are dropped
    assert ev.parse_evidence_block(notes) == {0: items[0], 2: items[2]}
    # Stored submission round-trips, and the referee saw the evidence block.
    assert client.get(f"/api/milestones/{m1['id']}/submissions").json()[0]["notes"] == notes
    assert "[Criterion 3] Hex codes in brand_check.pdf" in seen["text"]
    audit = client.get(f"/api/contracts/{seeded['id']}/audit").json()
    received = next(e for e in audit if e["action"] == "submission.received")
    assert received["details"]["evidence_items"] == 2


def test_evidence_reaches_the_gemini_prompt(client, ctx, seeded, monkeypatch):
    monkeypatch.setattr(type(ctx.gemini), "enabled", property(lambda self: True))
    prompts = []

    def fake(prompt, schema, system_instruction=None, **kw):
        prompts.append(prompt)
        return referee_agent._GVerdict(decision="needs_review", confidence=0.5, reasoning="r", criteria_results=[])

    monkeypatch.setattr(ctx.gemini, "generate_json", fake)
    m1 = seeded["milestones"][0]
    r = client.post(f"/api/milestones/{m1['id']}/submit",
                    data={"notes": "", "evidence": json.dumps(["Load test: k6_summary.txt, p95 180 ms"])})
    assert r.status_code == 200, r.text
    assert "[Criterion 1] Load test: k6_summary.txt, p95 180 ms" in prompts[0]
    assert "evidence_type" in prompts[0]


# ---------------- heuristic: claim-only handling ----------------

CLAIM_CASES = [
    ("API supports 1,000 concurrent users", "The API easily supports 1,000 concurrent users, it is very fast and great."),
    ("No high or critical vulnerabilities are reported by a dependency scan",
     "The app is fully secure, there are no high or critical vulnerabilities, a dependency scan would show that."),
    ("Homepage copy is delivered", "Homepage copy is done and delivered as requested, you will love it."),
]


@pytest.mark.parametrize("criterion,text", CLAIM_CASES)
def test_heuristic_claim_only_is_not_met(criterion, text):
    out = referee_agent.heuristic_referee([criterion], text)
    r = out["criteria_results"][0]
    assert r.met is False
    assert r.evidence_type == "assertion_only"
    assert r.evidence.startswith("Claim only")
    assert out["decision"] == "needs_review"  # unproven, not proven-failed: a human decides


def test_heuristic_accepts_checkable_evidence():
    criterion = "API supports 1,000 concurrent users"
    text = ("Load test with k6 against staging: 1,000 concurrent users for 10 minutes, p95 latency 180 ms, "
            "0 errors (k6_summary.txt attached).")
    out = referee_agent.heuristic_referee([criterion], text)
    assert out["criteria_results"][0].met is True
    assert out["criteria_results"][0].evidence_type in referee_agent.PROOF_TYPES
    assert out["decision"] == "approve"


def test_heuristic_mixed_proof_and_claim_needs_review():
    criteria = ["Unit tests pass in CI", "API supports 1,000 concurrent users"]
    text = ("Unit tests pass in CI. The CI run #482 log for the unit tests: 'pytest: 214 passed, 0 failed in 38.2s'. "
            "The API easily supports 1,000 concurrent users.")
    out = referee_agent.heuristic_referee(criteria, text)
    assert [r.met for r in out["criteria_results"]] == [True, False]
    assert out["decision"] == "needs_review"


@pytest.mark.parametrize("sentence,expected", [
    ("Staging: https://staging.example.in/v1", "link"),
    ("Final logo delivered as logo.svg and logo.png", "artifact"),
    ("CI output: 'pytest: 214 passed, 0 failed'", "log_or_output"),
    ("Translated 45 of 45 pages, 31,240 words in total", "specific_detail"),
    ("Everything is 100% done, guaranteed", "assertion_only"),
])
def test_classify_evidence(sentence, expected):
    assert referee_agent.classify_evidence(sentence, "Pages are translated") == expected


# ---------------- Gemini normalisation guardrails ----------------

def _g(decision, *rows):
    return referee_agent._GVerdict(
        decision=decision, confidence=0.9, reasoning="r",
        criteria_results=[referee_agent._GCriterion(criterion=c, evidence_type=t, met=m, evidence="e") for c, t, m in rows])


def test_gemini_met_on_assertion_only_is_downgraded():
    out = referee_agent._normalize_gemini(
        _g("approve", ("A", "log_or_output", True), ("B", "assertion_only", True)), ["A", "B"])
    assert [r.met for r in out["criteria_results"]] == [True, False]
    assert out["criteria_results"][1].evidence.startswith("[Guardrail: claim without checkable proof")
    assert out["decision"] == "needs_review"


def test_gemini_unknown_evidence_type_is_not_proof():
    out = referee_agent._normalize_gemini(_g("approve", ("A", "vibes", True)), ["A"])
    assert out["criteria_results"][0].met is False and out["criteria_results"][0].evidence_type == "none"
    assert out["decision"] == "needs_review"


def test_gemini_reject_on_unproven_only_becomes_needs_review():
    out = referee_agent._normalize_gemini(_g("reject", ("A", "assertion_only", False), ("B", "none", False)), ["A", "B"])
    assert out["decision"] == "needs_review"


def test_gemini_reject_with_evidence_of_failure_stays_reject():
    out = referee_agent._normalize_gemini(_g("reject", ("A", "specific_detail", False), ("B", "link", True)), ["A", "B"])
    assert out["decision"] == "reject"


def test_gemini_approve_with_all_proof_stays_approve():
    out = referee_agent._normalize_gemini(_g("approve", ("A", "artifact", True), ("B", "link", True)), ["A", "B"])
    assert out["decision"] == "approve"
