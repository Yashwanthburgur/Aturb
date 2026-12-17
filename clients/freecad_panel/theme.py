"""Theme constants for the ATURB FreeCAD panel.

Pure Python: no Qt, no FreeCAD, no third-party imports. The stylesheet is
scoped so every selector starts with ``#AturbDockPanel`` and never leaks
into the rest of the FreeCAD UI.
"""

STATUS_BADGES = {
    "disconnected": ("Disconnected", "muted"),
    "ready": ("Connected", "ok"),
    "working": ("Workspace", "busy"),
    "pending": ("Pending review", "warn"),
    "question": ("Question", "info"),
    "error": ("Error", "err"),
}


def badge_spec(state: str) -> tuple[str, str]:
    """Return the (label, variant) for a badge state, defaulting to disconnected."""
    return STATUS_BADGES.get(state, STATUS_BADGES["disconnected"])


NOTICE_TEXT = ("The model opened from ATURB is rebuilt from code on every "
               "change. Edits made by hand in FreeCAD are not kept.")
PROMPT_PLACEHOLDER = "Describe the change or the part to build... (Ctrl+Enter to send)"
WELCOME_TITLE = "ATURB engineering agent"
WELCOME_HINT = ("Connect to a workspace, then describe the part to build or the "
                "change to make. The agent proposes a revision; you approve it here.")

PANEL_QSS = """
#AturbDockPanel #AturbDockRoot {
    background-color: #161a20;
    color: #e6edf3;
    font-family: "Segoe UI", sans-serif;
    font-size: 12px;
}
#AturbDockPanel #AturbHeaderBar {
    background-color: #1c222b;
    border-bottom: 1px solid #2b3340;
}
#AturbDockPanel #AturbHeaderTitle {
    color: #e6edf3;
    font-size: 14px;
    font-weight: 700;
}
#AturbDockPanel #AturbHeaderSubtitle {
    color: #8b98a9;
    font-size: 11px;
}
#AturbDockPanel #AturbStatusPill {
    border-radius: 9px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
    border: 1px solid transparent;
}
#AturbDockPanel #AturbStatusPill[state="muted"] {
    background-color: #232a33;
    color: #9aa7b4;
    border-color: #2b3340;
}
#AturbDockPanel #AturbStatusPill[state="ok"] {
    background-color: #123524;
    color: #4ade80;
    border-color: #1f883d;
}
#AturbDockPanel #AturbStatusPill[state="busy"] {
    background-color: #1b2a44;
    color: #7cc4ff;
    border-color: #3b82f6;
}
#AturbDockPanel #AturbStatusPill[state="warn"] {
    background-color: #33270f;
    color: #fbbf24;
    border-color: #d97706;
}
#AturbDockPanel #AturbStatusPill[state="info"] {
    background-color: #0f2a3a;
    color: #38bdf8;
    border-color: #0ea5e9;
}
#AturbDockPanel #AturbStatusPill[state="err"] {
    background-color: #3a1518;
    color: #f87171;
    border-color: #ef4444;
}
#AturbDockPanel #AturbHeaderToggle {
    background-color: transparent;
    color: #9aa7b4;
    border: 1px solid #2b3340;
    border-radius: 4px;
    padding: 3px 8px;
    font-size: 11px;
}
#AturbDockPanel #AturbHeaderToggle:hover {
    color: #e6edf3;
    border-color: #3b82f6;
}
#AturbDockPanel #AturbHeaderToggle:checked {
    color: #e6edf3;
    background-color: #232a33;
    border-color: #3b82f6;
}
#AturbDockPanel #AturbConnectDrawer,
#AturbDockPanel #AturbHistoryDrawer {
    background-color: #1a2029;
    border-bottom: 1px solid #2b3340;
}
#AturbDockPanel #AturbNotice {
    color: #8b98a9;
    font-size: 10px;
}
#AturbDockPanel #AturbConnectBtn {
    background-color: #2563eb;
    color: #ffffff;
    border: none;
    border-radius: 4px;
    padding: 4px 12px;
    font-weight: 600;
}
#AturbDockPanel #AturbConnectBtn:hover {
    background-color: #1d4ed8;
}
#AturbDockPanel #AturbConnectBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
}
#AturbDockPanel QSpinBox {
    background-color: #0f1318;
    color: #e6edf3;
    border: 1px solid #2b3340;
    border-radius: 4px;
    padding: 2px 4px;
}
#AturbDockPanel #AturbHistoryList {
    background-color: #12161c;
    color: #cbd5e1;
    border: 1px solid #2b3340;
    border-radius: 4px;
    font-size: 11px;
}
#AturbDockPanel #AturbHistoryList::item:selected {
    background-color: #1e293b;
}
#AturbDockPanel #AturbRollbackBtn {
    background-color: #232a33;
    color: #e6edf3;
    border: 1px solid #2b3340;
    border-radius: 4px;
    padding: 4px 10px;
}
#AturbDockPanel #AturbRollbackBtn:hover {
    border-color: #3b82f6;
}
#AturbDockPanel #AturbRollbackBtn:disabled {
    color: #64748b;
}
#AturbDockPanel #AturbFeedScroll {
    background-color: #12161c;
    border: none;
}
#AturbDockPanel #AturbFeedContainer {
    background-color: #12161c;
}
#AturbDockPanel QFrame#AturbWelcomeCard {
    background-color: #161d26;
    border: 1px dashed #2b3340;
    border-radius: 8px;
}
#AturbDockPanel QFrame#AturbUserCard {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
}
#AturbDockPanel QFrame#AturbQuestionCard {
    background-color: #132634;
    border: 1px solid #1e3a4c;
    border-left: 3px solid #38bdf8;
    border-radius: 6px;
}
#AturbDockPanel QFrame#AturbWorkingCard {
    background-color: #1b2230;
    border: 1px solid #2b3340;
    border-left: 3px solid #3b82f6;
    border-radius: 6px;
}
#AturbDockPanel QFrame#AturbDiffCard {
    background-color: #1a2029;
    border: 1px solid #2e3847;
    border-left: 3px solid #f59e0b;
    border-radius: 6px;
}
#AturbDockPanel QFrame#AturbDiffCard[state="approved"] {
    border-left: 3px solid #22c55e;
}
#AturbDockPanel QFrame#AturbWarningBox {
    background-color: #2b2112;
    border: 1px solid #d97706;
    border-radius: 4px;
}
#AturbDockPanel QFrame#AturbReceiptCard {
    background-color: #181e26;
    border: 1px solid #27303d;
    border-radius: 6px;
}
#AturbDockPanel QFrame#AturbErrorCard {
    background-color: #2b1619;
    border: 1px solid #4c1d1d;
    border-left: 3px solid #ef4444;
    border-radius: 6px;
}
#AturbDockPanel QLabel#AturbCardLabel {
    color: #8b98a9;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}
#AturbDockPanel QLabel#AturbCardBody {
    color: #e6edf3;
    font-size: 12px;
}
#AturbDockPanel QLabel#AturbCardMuted {
    color: #8b98a9;
    font-size: 11px;
}
#AturbDockPanel QLabel#AturbDiffTitle {
    color: #e6edf3;
    font-size: 12px;
    font-weight: 700;
}
#AturbDockPanel QLabel#AturbDiffPill {
    background-color: #33270f;
    color: #fbbf24;
    border: 1px solid #d97706;
    border-radius: 8px;
    padding: 1px 8px;
    font-size: 10px;
    font-weight: 600;
}
#AturbDockPanel QLabel#AturbMono {
    color: #cbd5e1;
    font-family: "Consolas", monospace;
    font-size: 11px;
}
#AturbDockPanel QLabel#AturbWarningTitle {
    color: #fde68a;
    font-size: 10px;
    font-weight: 700;
}
#AturbDockPanel QLabel#AturbWarningText {
    color: #fde68a;
    font-size: 11px;
}
#AturbDockPanel QLabel#AturbReceiptText {
    color: #9aa7b4;
    font-size: 11px;
}
#AturbDockPanel QLabel#AturbWelcomeTitle {
    color: #e6edf3;
    font-size: 13px;
    font-weight: 700;
}
#AturbDockPanel QLabel#AturbWelcomeHint {
    color: #8b98a9;
    font-size: 11px;
}
#AturbDockPanel #AturbRawToggle {
    background: transparent;
    color: #8b98a9;
    border: none;
    text-align: left;
    font-size: 11px;
    padding: 2px 0;
}
#AturbDockPanel #AturbRawToggle:hover {
    color: #e6edf3;
}
#AturbDockPanel #AturbRawReport {
    background-color: #0f1318;
    color: #cbd5e1;
    border: 1px solid #2b3340;
    border-radius: 4px;
    font-family: "Consolas", monospace;
    font-size: 10px;
}
#AturbDockPanel #AturbReviewBar {
    background-color: #1c222b;
    border-top: 1px solid #2b3340;
}
#AturbDockPanel #AturbReviewHint {
    color: #fbbf24;
    font-size: 11px;
}
#AturbDockPanel #AturbApproveBtn {
    background-color: #1f883d;
    color: #ffffff;
    border: none;
    border-radius: 4px;
    padding: 6px 14px;
    font-weight: 600;
}
#AturbDockPanel #AturbApproveBtn:hover {
    background-color: #2ea043;
}
#AturbDockPanel #AturbApproveBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
}
#AturbDockPanel #AturbRejectBtn {
    background-color: #b42318;
    color: #ffffff;
    border: none;
    border-radius: 4px;
    padding: 6px 14px;
    font-weight: 600;
}
#AturbDockPanel #AturbRejectBtn:hover {
    background-color: #d92d20;
}
#AturbDockPanel #AturbRejectBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
}
#AturbDockPanel #AturbComposerBar {
    background-color: #1c222b;
    border-top: 1px solid #2b3340;
}
#AturbDockPanel #AturbPromptInput {
    background-color: #0f1318;
    color: #e6edf3;
    border: 1px solid #2b3340;
    border-radius: 6px;
    padding: 6px;
    selection-background-color: #3b82f6;
}
#AturbDockPanel #AturbPromptInput:focus {
    border: 1px solid #3b82f6;
}
#AturbDockPanel #AturbSendBtn {
    background-color: #2563eb;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 6px 16px;
    font-weight: 600;
}
#AturbDockPanel #AturbSendBtn:hover {
    background-color: #1d4ed8;
}
#AturbDockPanel #AturbSendBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
}
#AturbDockPanel QScrollBar:vertical {
    background: #12161c;
    width: 10px;
    margin: 0;
}
#AturbDockPanel QScrollBar::handle:vertical {
    background: #2b3340;
    border-radius: 5px;
    min-height: 24px;
}
#AturbDockPanel QScrollBar::add-line:vertical,
#AturbDockPanel QScrollBar::sub-line:vertical {
    height: 0;
}
#AturbDockPanel QFrame#AturbTraceCard {
    background-color: #161d26;
    border-bottom: 1px solid #2b3340;
}
#AturbDockPanel #AturbTraceHeader {
    background: transparent;
    color: #9aa7b4;
    border: none;
    text-align: left;
    padding: 3px 0;
    font-size: 11px;
    font-weight: 600;
}
#AturbDockPanel #AturbTraceHeader:hover {
    color: #e6edf3;
}
#AturbDockPanel #AturbTraceScroll {
    background: #12161c;
    border: 1px solid #2b3340;
    border-radius: 4px;
}
#AturbDockPanel #AturbTracePlaceholder {
    color: #8b98a9;
    font-size: 11px;
    padding: 6px 4px;
}
#AturbDockPanel QFrame#AturbTraceRow {
    background: #1a2029;
    border: 1px solid #27303d;
    border-radius: 4px;
}
#AturbDockPanel #AturbTraceStatus {
    color: #4ade80;
    font-size: 10px;
    font-weight: 700;
}
#AturbDockPanel #AturbTraceStatus[state="running"] {
    color: #7cc4ff;
}
#AturbDockPanel #AturbTraceStatus[state="warn"] {
    color: #fbbf24;
}
#AturbDockPanel #AturbTraceStatus[state="error"] {
    color: #f87171;
}
#AturbDockPanel #AturbTraceTitle {
    color: #cbd5e1;
    font-size: 11px;
}
#AturbDockPanel #AturbTraceInspect {
    background: transparent;
    color: #8b98a9;
    border: none;
    text-align: left;
    padding: 1px 0;
    font-size: 10px;
}
#AturbDockPanel #AturbTraceInspect:hover {
    color: #e6edf3;
}
#AturbDockPanel #AturbTraceDetail {
    background-color: #0f1318;
    color: #cbd5e1;
    border: 1px solid #2b3340;
    border-radius: 4px;
    font-family: "Consolas", monospace;
    font-size: 10px;
}
#AturbDockPanel QFrame#AturbSpecCard {
    background-color: #161d26;
    border-bottom: 1px solid #2b3340;
}
#AturbDockPanel #AturbSpecToggle {
    background: transparent;
    color: #cbd5e1;
    border: none;
    font-weight: 600;
}
#AturbDockPanel #AturbSpecBadge {
    color: #fbbf24;
    font-size: 10px;
    font-weight: 600;
}
#AturbDockPanel #AturbSpecSummary {
    color: #e6edf3;
    font-weight: 600;
}
#AturbDockPanel #AturbSpecNotes,
#AturbDockPanel #AturbSpecDimensions,
#AturbDockPanel #AturbSpecIssues,
#AturbDockPanel #AturbSpecChecks,
#AturbDockPanel #AturbSpecStatus {
    color: #8b98a9;
    font-size: 10px;
}
#AturbDockPanel #AturbSpecAttachBtn,
#AturbDockPanel #AturbSpecConfirmBtn,
#AturbDockPanel #AturbSpecBuildBtn {
    background-color: #2563eb;
    color: #ffffff;
    border: none;
    border-radius: 4px;
    padding: 4px 8px;
    font-size: 10px;
}
#AturbDockPanel #AturbSpecAttachBtn:disabled,
#AturbDockPanel #AturbSpecConfirmBtn:disabled,
#AturbDockPanel #AturbSpecBuildBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
}
#AturbDockPanel #AturbSpecProjection,
#AturbDockPanel QLineEdit {
    background-color: #0f1318;
    color: #e6edf3;
    border: 1px solid #2b3340;
    border-radius: 4px;
    padding: 3px 5px;
}
"""
