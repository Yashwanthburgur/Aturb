# FreeCAD panel

The FreeCAD panel is a thin loopback HTTP client of the ATURB viewer server (`aturb view`). It talks to the server's JSON API over `127.0.0.1` and imports nothing from `aturb/` or `clients/viewer/`; it depends only on the Python standard library and, optionally, on FreeCAD's own Python modules when embedded in the CAD. It is not a CAD plugin and it never creates geometry: it reads the manifest, the history and the declared artifacts, and it posts edit, approval, rejection, rollback and generation requests to the server, which owns the workspace and the model.

## Prerequisites

- FreeCAD 1.0.1 (Python 3.11.12, Qt 5.15.15 / PySide2).
- The ATURB `uv` environment synced (`uv sync`).

## Start the viewer server

The `aturb view` command has no `--port` flag; the port is set with the `ATURB_VIEW_PORT` environment variable. To start the viewer on port 8765:

```powershell
$env:ATURB_VIEW_PORT = "8765"; aturb view <workspace>
```

## Run the panel

Either point FreeCAD's Macro path at `clients/freecad_panel` and run `ATURB.FCMacro`, or copy `ATURB.FCMacro` into `%APPDATA%\FreeCAD\Macro\` and set `ATURB_REPO_ROOT` (or `REPO_ROOT` inside the macro) to the repository root. The macro opens a dock panel titled "ATURB" on the right side of the main window.

## Buttons

- **Connect** — fetch the manifest and history; opens the active model (and the pending candidate, if any).
- **Send** — edit the active part, or generate a new one when the workspace is empty.
- **Approve / Reject** — approve or reject the pending revision.
- **Rollback** — roll back to a verified revision selected in the history list.

## Known limits

- One pending edit at a time; a pending revision blocks further edits until it is approved or rejected.
- Edits made by hand in FreeCAD are not kept; the model is rebuilt from code on every change.
