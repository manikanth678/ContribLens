"""Offline tests for Task 1: contributor-intent detection."""

from __future__ import annotations

from engine.intent import statements


def _kinds(text: str, maintainer: bool = False) -> list[str]:
    return [kind for kind, _ in statements(text, maintainer)]


def test_explicit_claim_is_ownership():
    assert "ownership_claim" in _kinds("I will take this issue.")


def test_conditional_offer_is_ownership_with_conditional_reason():
    results = list(statements("I can take this if no one else is working on it.", False))
    kinds = [kind for kind, _ in results]
    reasons = [reason for _, reason in results]
    assert "ownership_claim" in kinds
    assert any("subject to" in r.lower() or "conditions" in r.lower() for r in reasons), reasons


def test_negated_claim_is_ignored():
    kinds = _kinds("I am not working on this.")
    assert "ownership_claim" not in kinds
    assert "conditional_interest" not in kinds


def test_quoted_claim_is_ignored():
    kinds = _kinds('> "I will take this" — someone wrote earlier.')
    assert "ownership_claim" not in kinds


def test_withdrawal_is_detected():
    kinds = _kinds("I am withdrawing my earlier claim.")
    assert "claim_withdrawn" in kinds


def test_historical_reference_is_not_current_claim():
    kinds = _kinds("I worked on this last year.")
    assert "ownership_claim" not in kinds
    assert "historical_claim" in kinds


def test_work_already_started_is_ownership():
    assert "ownership_claim" in _kinds("I've already started working on this.")


def test_pr_preparation_is_ownership():
    assert "ownership_claim" in _kinds("I'm drafting a PR for this.")


def test_maintainer_approved_is_ownership():
    kinds = _kinds("Maintainer approved my contribution.", maintainer=False)
    assert "ownership_claim" in kinds
