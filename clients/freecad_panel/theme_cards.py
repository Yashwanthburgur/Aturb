"""Card stylesheet blocks for the ATURB FreeCAD panel.

Pure Python strings only: no Qt, no FreeCAD, no third-party imports. The
blocks are concatenated back into ``PANEL_QSS`` by ``theme.py`` in the same
order, so the assembled stylesheet is byte-for-byte unchanged.
"""

CARDS_QSS = """#AturbDockPanel QLabel#AturbWelcomeTitle {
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
#AturbDockPanel QComboBox {
    background-color: #0f1318; color: #e6edf3; border: 1px solid #2b3340;
    border-radius: 4px; padding: 4px 8px; min-height: 22px;
}
#AturbDockPanel QComboBox:hover, #AturbDockPanel QComboBox:focus {
    border-color: #3b82f6;
}
#AturbDockPanel QComboBox:disabled {
    background-color: #161a20; color: #64748b;
}
#AturbDockPanel QComboBox::drop-down {
    background-color: #1c222b; border-left: 1px solid #2b3340; width: 20px;
}
#AturbDockPanel QComboBox QAbstractItemView {
    background-color: #161d26; color: #e6edf3; border: 1px solid #2b3340;
    selection-background-color: #2563eb; selection-color: #ffffff; outline: 0;
}
#AturbDockPanel #AturbConnectionStatus {
    color: #9aa7b4; font-size: 11px;
}
#AturbDockPanel #AturbFlatPatternBar {
    background-color: #181e26; border-top: 1px solid #2b3340;
}
#AturbDockPanel #AturbFlatPatternLabel {
    color: #cbd5e1; font-size: 11px;
}
#AturbDockPanel #AturbExportDxfBtn {
    background-color: #232a33; color: #e6edf3; border: 1px solid #2b3340;
    border-radius: 4px; padding: 4px 10px;
}
#AturbDockPanel #AturbCancelBtn {
    background-color: #7f1d1d; color: #ffffff; border: 1px solid #b91c1c;
    border-radius: 6px; padding: 6px 12px; font-weight: 600;
}
#AturbDockPanel #AturbCancelBtn:hover {
    background-color: #991b1b;
}
#AturbDockPanel #AturbCancelBtn:disabled {
    background-color: #1e293b; color: #64748b; border-color: #2b3340;
}
#AturbDockPanel #AturbSelectionChip {
    background-color: #132634; color: #7cc4ff; border: 1px solid #1e3a4c;
    border-radius: 10px; padding: 2px 8px; font-size: 10px;
}
#AturbDockPanel #AturbIntentBadge {
    background-color: #232a33; color: #cbd5e1; border: 1px solid #334155;
    border-radius: 8px; padding: 1px 8px; font-size: 10px;
}
"""
