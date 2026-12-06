# Pillow — verified

Installed version: **Pillow 13.0.0** (declared as a direct dependency in
`pyproject.toml`, installed via `uv add pillow`).

Verified on 2026-12-06 in the `uv` environment. Only the calls below were
executed; nothing is copied from documentation.

| Call                                                | Purpose                                        | Verified | Notes                                                                   |
| --------------------------------------------------- | ---------------------------------------------- | -------- | ----------------------------------------------------------------------- |
| `Image.open(path)`                                  | Open an image file                             | Yes      | Used via `aturb/agent/images.py`.                                       |
| `Image.convert("RGB")`                              | Normalise any mode (e.g. RGBA, palette) to RGB | Yes      | `Image.new("RGBA", ...).convert("RGB")` returned mode `RGB`.            |
| `Image.thumbnail((w, h), Image.Resampling.LANCZOS)` | Downscale in place, preserving aspect ratio    | Yes      | `(3200, 1600)` → `(1600, 800)` with `(1600, 1600)` box. Never upscales. |
| `Image.Resampling.LANCZOS`                          | Resampling filter for `thumbnail`              | Yes      | `Image.Resampling.LANCZOS == 1`.                                        |
| `Image.save(buffer, format="PNG")`                  | Encode to PNG into a `BytesIO`                 | Yes      | Round-trip reopened as `PNG (1600, 800) RGB`.                           |
| `Image.save(buffer, format="JPEG", quality=q)`      | Encode to JPEG at a quality level              | Yes      | `quality=85` produced a valid JPEG.                                     |

Notes:

- `Image.thumbnail` only shrinks; it never enlarges a smaller image.
- `Image.getdata()` is deprecated in Pillow 13 and scheduled for removal in
  Pillow 14; use `numpy.asarray(image)` instead (see
  `tools/spikes/render_spike.py`).
- `aturb/agent/images.py` is imported lazily by its callers and is never
  imported at CLI startup, so the lazy-import checks stay green.
