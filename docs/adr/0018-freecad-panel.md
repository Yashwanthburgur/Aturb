# ADR-0018: FreeCAD panel

Date: 2026-12-03
Status: Accepted

## Context

Engineers work inside FreeCAD; browser and CLI tools add friction, yet importing `aturb/` inside FreeCAD breaks the two-Pythons boundary.

## Decision

Build `clients/freecad_panel/` as a thin PySide dock client of the viewer server's loopback JSON API (`127.0.0.1:<port>`). It imports nothing from `aturb/` or `clients/viewer/` (enforced by an AST test), runs every HTTP call on a background `QThread`, previews pending candidates via `GET /api/pending/files/<kind>` before approval, and treats opened `.FCStd` files as rebuildable build products.

## Consequences

FreeCAD stays responsive during long edits, the two-Pythons boundary holds, and the panel reuses every approval, change-report and rollback guarantee of the viewer server.
