# Environment

## Operating system

Microsoft Windows 11 Home Single Language

Recorded with `(Get-CimInstance Win32_OperatingSystem).Caption`.

## Tools (git, uv, Python)

- Git: `git version 2.47.1.windows.1` (from `git --version`)
- uv: `uv 0.12.6 (7938ca5d5 2026-08-25 x86_64-pc-windows-msvc)` (from `uv --version`)
- Python: `Python 3.12.1` (from `uv run python --version`; this is the pinned version in
  `.python-version`, and `pyproject.toml` allows `>=3.11,<3.13`)

## FreeCAD

FreeCAD version: 1.0.1 (build 39285 Git, 2025-05-14).

Path pattern of the command-line executable:

`C:\Program Files\FreeCAD <version>\bin\freecadcmd.exe`

It was found by listing the `FreeCAD*` folders under `C:\Program Files` and then
searching each one recursively for a file matching `*cmd*.exe`. The executable name
differs between FreeCAD versions, so the search is the reliable step, not a fixed name.

## Running FreeCAD headless

Command form that worked (from the repository root):

`uv run python tools/spikes/run_fc.py tools/spikes/fc_hello.py`

which runs the configured executable with the script path as its only argument, e.g.
`"C:/Program Files/FreeCAD 1.0/bin/freecadcmd.exe" <absolute path to the script>`.

The process exits on its own (verified in T1.10: `EXIT: 0`, no hang, no timeout). The
script's own `print` output arrives on stdout. `freecadcmd.exe` also writes its banner
(`FreeCAD 1.0.1, Libs: ...`) to stdout before the script output; stdout is otherwise
empty of surprises and stderr is empty.

## Passing data into FreeCAD scripts

Works: the script path goes on the command line; all other data goes in environment
variables. The pattern verified in T1.11 is a JSON request file whose absolute path is
passed in `ATURB_REQUEST`, read inside the script with `os.environ["ATURB_REQUEST"]` and
then opened as UTF-8. Command used:

`uv run python tools/spikes/run_fc.py tools/spikes/fc_args.py --env ATURB_REQUEST=<absolute path to sample_request.json>`

Observed: `EXIT: 0`, then
`REQUEST_PATH: <absolute path>` and `REQUEST_JSON: {'hello': 'world'}`.

Notes:

- `run_fc.py --env KEY=VALUE` copies the current environment and adds the pair, so the
  child sees it normally.
- The value must already be an absolute path when it reaches `run_fc.py`. `$PWD` in the
  card's example is PowerShell syntax and is not expanded by `cmd.exe`, so on this machine
  the absolute path was written out in full.
- No separate `--` argument channel is used; everything beyond the script path is shell
  quoting, which is why the environment variable is the transport.

## Exit codes and error output

An exception in a script does **not** change the exit code. Verified in T1.12 with
`tools/spikes/fc_raise.py` (contents: `raise RuntimeError("planted failure")`):

- Observed exit code: **0** (`EXIT: 0`), identical to a script that succeeds.
- `planted failure` appeared in **STDERR only**, not in stdout.
- The stderr text is a single line, not a Python traceback:

  `Exception while processing file: <absolute script path> [planted failure]`

- stdout contained only the usual FreeCAD banner.

Consequence for the harness: the exit code cannot be trusted to mean "the build
worked". Success must be judged from a result that the script itself writes out, and the
stderr line is the only evidence an exception happened.

## Timeouts and killing processes

Verified in T1.28. The runner (`tools/spikes/run_fc.py`) starts the CAD executable with
`subprocess.Popen` and waits with `proc.communicate(timeout=<seconds>)`. `communicate`
drains stdout and stderr while it waits, so a script that writes more output than a pipe
buffer holds cannot deadlock the runner. When the timeout expires, the whole process tree
is killed with Windows `taskkill`:

```
subprocess.run(
    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
    capture_output=True,
    timeout=KILL_GRACE_S,
)
```

- `/T` kills the child processes the CAD process started, not just the process itself.
- `/F` forces termination; no graceful shutdown is attempted.
- The `taskkill` result is checked. If it fails or is unavailable, the runner falls back to
  killing the direct child with `proc.kill()`.
- Every cleanup wait is bounded by `KILL_GRACE_S` (10 s, a starting default), so cleanup
  can never hang.
- The child is reaped and the pipes are released before the runner returns.
- After the kill, the runner prints `TIMEOUT` and exits with code **3**. Cleanup never
  changes that outcome.

Observed with `tools/spikes/fc_loop.py` (contents: `while True: pass`):

```
uv run python tools/spikes/run_fc.py tools/spikes/fc_loop.py --timeout 5
```

Output: `TIMEOUT`, exit code `3`. The follow-up check
`Get-Process | Where-Object { $_.ProcessName -like "*freecad*" }` printed nothing, so no
FreeCAD process survived the timeout.

Note: a FreeCAD GUI window must be closed before this test, otherwise the pre-existing GUI
process shows up in the process list and masks the result.

## PartDesign headless findings

**T1.24 — Determinism spike**: Two builds of `projects/demo/parts/plt0001_base_plate.py` into separate output directories (`out1/` and `out2/`). Both builds completed successfully (RESULT status "ok"). Both STEP files measured with build123d (import_step, solid.volume, solid.area, solid.faces(), solid.bounding_box().size).

Measurements:

| Metric             | Build 1      | Build 2      | Difference | Expected  | Tolerance | Within tol? |
| ------------------ | ------------ | ------------ | ---------- | --------- | --------- | ----------- |
| Volume (mm³)       | 35214.601837 | 35214.601837 | 0.000000   | 35214.602 | 0.01      | ✅          |
| Surface area (mm²) | 16200.0      | 16200.0      | 0.0        | —         | 0.01      | ✅          |
| BBox X (mm)        | 120.000000   | 120.000000   | 0.000000   | 120       | 0.01      | ✅          |
| BBox Y (mm)        | 60.000000    | 60.000000    | 0.000000   | 60        | 0.01      | ✅          |
| BBox Z (mm)        | 5.000000     | 5.000000     | 0.000000   | 5         | 0.01      | ✅          |
| Face count         | 8            | 8            | 0          | —         | 0         | ✅          |
| is_valid           | True         | True         | —          | —         | —         | ✅          |

Conclusion: **Two builds identical: yes**. Volume, surface area, all three bounding-box dimensions, and face count agree exactly (differences 0.0) within the 0.01 mm tolerance.

> Note: The STEP files contain identical geometry. All measurements used calls already verified in docs/api_notes/build123d.md (import_step, solid.volume, solid.area, solid.faces(), solid.bounding_box().size, solid.is_valid).

**T1.26 — Hole vs Pocket spike**: Tested `PartDesign::Hole` feature for simple through-holes in the demo plate.

Hole feature properties verified via `dir()` (T1.26):

- `Diameter` (Base.Quantity, default 6.0 mm)
- `Depth` (Base.Quantity, default 25.0 mm)
- `DepthType` (str, enum: "Dimension", "ThroughAll", "ToLast", "UpToFace", "UpToShape", "TwoSided")
- `Profile` (accepts face reference tuple `(feature, "FaceN")` or sketch)
- `Refine` (bool, default True)
- `Tapered` (bool, default False)
- Other thread-related properties (ThreadType, ThreadSize, etc.) not used.

Build attempts:

1.  Hole with sketch Profile (`hole1.Profile = hs`): **Failed** — "Linked shape object is empty"
2.  Hole with face reference Profile (`hole1.Profile = (pad, "Face6")`), Diameter=10, DepthType="ThroughAll": **Builds OK** but **does not cut holes** (volume remains 36000 mm³, same as solid plate).
3.  Single Hole with two circles in sketch: **Same result** — builds OK, volume 36000 mm³.

For comparison, `PartDesign::Pocket` with same sketch cuts correctly: volume 35607.3 mm³ (one hole) → 35214.6 mm³ (two holes).

Measured Hole volume: **36000.000 mm³** (no material removed).
Expected volume (with holes): **35214.602 mm³**.

Recommendation: **Use Pocket for simple through-holes**. Hole feature does not cut material in headless FreeCAD 1.0.1 with the tested configurations.

## STEP export

Method that worked (T1.17): call `exportStep` on the shape of the object that `build(doc)`
returned, passing the full output path:

`obj.Shape.exportStep("<out dir>/<stem>.step")`

- `hasattr(box.Shape, "exportStep")` is `True` on FreeCAD 1.0.1; the signature is
  `exportStep(filename)`. The format flags are optional.
- It **returns `None`**, not a boolean, so the return value cannot be used to detect
  failure. The spike checks `os.path.isfile(...)` and `os.path.getsize(...) > 0` instead,
  and raises if either fails.
- FreeCAD writes a "Statistics on Transfer (Write)" banner plus
  `Step File Name : ...(170 ents)  Write Done` to stdout. That banner is normal output,
  not an error.
- The exported box STEP was 6854 bytes, and the FCStd saved alongside it 2417 bytes. Both
  non-zero is the acceptance check used in T1.17.
- Export happens after `doc.saveAs`, so the native file never depends on the export
  succeeding.

## Paths with spaces

**T1.27 — Paths with spaces spike**: Copied `projects/demo/parts/plt0001_base_plate.py` to `tools/spikes/my project/parts/plt0001_base_plate.py` (note the space in the folder name). Built with the spike harness, output to `tools/spikes/my project/out`.

Build command (environment variables quoted):

```
uv run python tools/spikes/run_fc.py tools/spikes/fc_build.py --env ATURB_PART="c:\Users\Yashwanth\OneDrive\Desktop\Aturb\tools\spikes\my project\parts\plt0001_base_plate.py" --env ATURB_OUT="c:\Users\Yashwanth\OneDrive\Desktop\Aturb\tools\spikes\my project\out"
```

RESULT: `{"status": "ok", "fcstd": "...\\tools\\spikes\\my project\\out\\plt0001_base_plate.FCStd", "step": "...\\tools\\spikes\\my project\\out\\plt0001_base_plate.step", "states": {...}}`

All features `['Up-to-date']`. STEP exported successfully (248 entities).

Cleanup: Deleted `tools/spikes/my project` folder. Verification: `Test-Path "tools\spikes\my project"` → `False`.

Conclusion: **Builds work correctly with spaces in the project path**. Environment variables must be quoted when passed to the harness.

## Reproduce from scratch

Follow these steps on a clean Windows machine to get the same working environment.

1. Install Git for Windows from <https://git-scm.com/download/win>, and confirm it is on
   `PATH` with `git --version`.
2. Install uv from <https://docs.astral.sh/uv/getting-started/installation/> (on Windows:
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`),
   and confirm it with `uv --version`.
3. Clone the repository:
   `git clone https://github.com/yashwanthburgur/Aturb.git` then `cd Aturb`.
4. Create the environment and install the pinned Python and all dependencies:
   `uv sync`.
5. Install FreeCAD for Windows (the latest stable release, not a weekly build) from
   <https://www.freecad.org/downloads.php>, and open the GUI once to confirm it works.
   Find the command-line executable with:

   ```powershell
   Get-ChildItem "C:\Program Files" -Directory -Filter "FreeCAD*" | ForEach-Object { Get-ChildItem $_.FullName -Recurse -Filter "*cmd*.exe" -ErrorAction SilentlyContinue } | Select-Object FullName
   ```

6. Copy the config template to the gitignored local config and set the FreeCAD command:

   ```powershell
   Copy-Item aturb.example.toml aturb.local.toml
   ```

   Then edit `aturb.local.toml` and set the `cmd` value under `[packs.freecad]` to the full
   path found in step 5, for example
   `cmd = "C:/Program Files/FreeCAD 1.0/bin/freecadcmd.exe"`. Use forward slashes or
   doubled backslashes inside the TOML string. `aturb.local.toml` is gitignored and never
   committed.

7. Run the full test suite:

   ```powershell
   uv run pytest -q
   ```

   The FreeCAD-marked tests need the `cmd` path from step 6 to be correct. To run only the
   tests that do not need FreeCAD, use `uv run pytest -m "not freecad" -q`.
## Render timing

Measured on 2026-12-06 with `aturb.verify.render.render_views` +
`contact_sheet` (4 views at 800 x 800 px plus the 2 x 2 contact sheet), on an
AMD Ryzen 5 5500U with Radeon Graphics, 16 GB RAM, Windows 11
(10.0.26300.0), Python 3.12.1, numpy 2.5.4, Pillow 13.0.0:

| Part | Source | Time |
| ---- | ------ | ---- |
| `plate_2holes` (stub fixture) | `packs/stub/fixtures/plate_2holes.step` | 1.163 s |
| `enc0001` (enclosure housing, eval fixture) | `evals/tasks/enclosure_housing/project/out/enc0001/enc0001.step` | 2.348 s |
| `brk0002` (ribbed L bracket, eval fixture) | `evals/tasks/ribbed_l_bracket/project/out/brk0002/brk0002.step` | 1.358 s |

The eval fixtures are the committed public eval parts; no private material
was used. Times are single runs, not averages.
