# Testing the ATURB FreeCAD panel

Manual test checklist. Run the viewer server first:

```powershell
$env:ATURB_VIEW_PORT = "8765"; aturb view <workspace>
```

Then open FreeCAD and run `ATURB.FCMacro`.

1. **Server down** — with the server stopped, click Connect. The status line shows a friendly message naming `aturb view` and `ATURB_VIEW_PORT`, not a Python traceback.
2. **Connect** — with the server running, click Connect. The active model opens with its feature tree; the status line shows `connected — active revision r0001` (or `connected — empty workspace (ready to generate)`).
3. **Edit** — type an instruction and click Send. The 3D view stays responsive while the agent works. When the edit finishes, the candidate opens beside the active model, the report box shows the change report, and Approve/Reject are enabled. Click Approve; the candidate becomes the active model.
4. **Reject** — repeat step 3, then click Reject. The candidate closes, the active model stays, and the history shows the rejected revision.
5. **Ambiguous prompt** — type an ambiguous instruction (e.g. "make it bigger"). The report box shows `QUESTION: <question>` and the Send button stays enabled.
6. **Error state** — trigger a build failure (e.g. an instruction that produces invalid code). The report box shows the error, not a traceback, and Send is re-enabled.
7. **Rollback** — select an earlier verified revision in the history list and click Rollback. Confirm the dialog; the active model rolls back to that revision. Roll forward again by selecting a later revision and rolling back to it.
8. **Double macro** — run `ATURB.FCMacro` twice. Only one ATURB dock panel appears; the second run raises the existing panel instead of creating a duplicate.
