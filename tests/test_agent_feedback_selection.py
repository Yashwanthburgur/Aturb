"""Tests that the repair feedback preserves a multi-line assert_count candidate list."""

from __future__ import annotations

from aturb.agent.feedback import BuildFeedback, feedback_text

CANDIDATE_LIST = (
    "expected 4 edges, found 6\n"
    "  Edge1 center=(60.00, 30.00, 0.00) len=8.00\n"
    "  Edge2 center=(-60.00, 30.00, 0.00) len=8.00\n"
    "  Edge3 center=(60.00, -30.00, 0.00) len=8.00\n"
    "  Edge4 center=(-60.00, -30.00, 0.00) len=8.00\n"
    "  Edge5 center=(0.00, 0.00, 0.00) len=120.00\n"
    "  Edge6 center=(0.00, 0.00, 8.00) len=120.00"
)


def test_feedback_preserves_all_six_candidate_lines():
    build = BuildFeedback(
        status="failed", failure_kind="syntax_error", error_text=CANDIDATE_LIST)
    text = feedback_text(build)
    for index in range(1, 7):
        assert f"Edge{index} center=" in text
    assert "len=8.00" in text
    assert "len=120.00" in text
    assert "expected 4 edges, found 6" in text
