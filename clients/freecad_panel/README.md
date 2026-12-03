# FreeCAD panel

The FreeCAD panel is a thin loopback HTTP client of the ATURB viewer server (`aturb view`). It talks to the server's JSON API over `127.0.0.1` and imports nothing from `aturb/` or `clients/viewer/`; it depends only on the Python standard library and, optionally, on FreeCAD's own Python modules when embedded in the CAD. It is not a CAD plugin and it never creates geometry: it reads the manifest, the history and the declared artifacts, and it posts edit, approval, rejection, rollback and generation requests to the server, which owns the workspace and the model.
