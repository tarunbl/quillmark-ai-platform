"""Tests for the question guard (requirements Q8; design §2 row "Q8 (guard)").

Refuse cases: one per identifier Grace named. Pass cases: the near-misses that
ordinary policy questions contain (money, day counts, dates, regulation citations).
"""

import pytest

from quillmark_rag.guard import REFUSAL_MESSAGE, check_question


@pytest.mark.parametrize("question, reason", [
    ("Customer C-0000000038 wants to know the overdraft fee", "customer_or_account_id"),
    ("Who is the owner for account A-00001?", "customer_or_account_id"),
    ("Can we refund transaction t-0000001234?", "customer_or_account_id"),        # lower case too
    ("Customer SSN 912-45-6789 was charged twice, can we refund?", "ssn"),
    ("SSN 912456789, is the fee waived?", "ssn"),
    ("Card 4111 1111 1111 1111 was declined abroad, what's the fee?", "card_number"),
    ("Card 4111-1111-1111-1111 lost, replacement cost?", "card_number"),
    ("Account 1234567890 overdrawn, what's the fee?", "account_number"),
    ("Customer jane.doe@example.com asked about wire fees", "email"),
])
def test_q8_guard_refuses_customer_identifiers(question, reason):
    result = check_question(question)
    assert result.allowed is False
    assert result.reason == reason


@pytest.mark.parametrize("question", [
    "What does 12 CFR 1005.11 say about error resolution?",
    "Is the overdraft fee still $35, or did it change in October?",
    "Do we have 10 or 45 days to resolve a dispute?",
    "What changed in the fee schedule effective 2026-10-01?",
    "Is the $1,500 minimum daily balance waiver still in place?",
    "Who approves a dispute credit over $500?",
    "What's in Table 4 of the fee schedule?",
    "How many withdrawals are free each month, 6?",
    "What is the 60-day deadline under Regulation E 1005.6(b)(3)?",
])
def test_q8_guard_passes_ordinary_policy_questions(question):
    assert check_question(question).allowed is True


def test_q8_refusal_reason_never_contains_the_identifier():
    result = check_question("Customer SSN 912-45-6789 was charged twice")
    assert "912-45-6789" not in repr(result)  # what gets logged is the code only


def test_q8_refusal_message_does_not_echo_anything():
    assert "{" not in REFUSAL_MESSAGE  # a fixed message, never built from the question
