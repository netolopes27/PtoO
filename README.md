# PtoO — Photo to Outline

Turns a photo (or a scan of a pen trace) of a part resting on a printed ArUco calibration base
into an **SVG outline in millimeters**: the fit pocket for a custom gridfinity bin.

One API (`ptoo/session.py`) behind three front ends: a local **web app** with live preview and a
node editor, a batch **command line**, and an **MCP server** for AI agents. All of them save a
project file you can reopen. A new photo starts on the **AI** segmentation (no clicks); without
the model it falls back to the classic photo segmentation and says so.

## Setup

Python 3.11 or newer, with `numpy` and `opencv-python` (≥ 5.1) in a local virtual environment;
the rest is the standard library.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt     # Linux/macOS: .venv/bin/python
```

The AI model (MobileSAM, ~45 MB) is downloaded and checked on first use; `PTOO_MODEL_DIR` sets
where it is kept.

## 1. Print the calibration base

```bash
.venv/Scripts/python -m ptoo target --out base.svg
```

Print `base.svg` on A4 at **100% scale** (no "fit to page"). The part goes on the white center,
inside the grey guide ring when it fits; keep every marker of the frame visible in the photo.

## 2. Photograph the part

Shoot from straight above, with even light and the whole sheet in frame on a darker table (its
edges give the printer scale), and **do not crop** the photo. Perspective makes edges that stand above the paper look **bigger** (more on the side
away from the camera), so the taller the part, the more this matters. For the most accurate
outline, trace around the part with a pen and scan the sheet (method `trace`): a scan has no
shadow and no parallax. With a photo, PtoO reads the camera from the EXIF and the printed base;
give the overall length and width of the part (or the height of its widest section,
`widest_z_mm`) and it shrinks the outline back to the real size. A part with mixed heights (a
board with tall connectors) does not fit one correction: with the **Heights** tool, click on the
edge of each raised part (its outer face) and give its height above the paper; only that face is
pulled back by its own parallax. The pocket then keeps a clearance per side that comes from the
photo's own precision (how soft the part's edge is, the guide ring fit, how well the sheet
gives the scale): typically 0.13–0.21 mm, more when the part hides the guide ring.

## 3. Get the outline

### App

```bash
.venv/Scripts/python -m ptoo gui [photo.jpg | photo.ptoo.json]
```

The app opens in your browser (it runs only on this computer, at `http://127.0.0.1:<port>`).

- **Open image…** (or drop a file on the view) loads a photo or a pen-trace scan. Every
  parameter change re-runs the detection and redraws the outline (cyan) over the rectified
  photo; the dashed magenta line is the silhouette the pocket was fitted to, **Mask overlay**
  shows the raw segmentation. **Reset to defaults** puts every parameter back.
- The bottom bar shows the part and pocket size, the clearance, **Contains** (fraction of the
  part inside the pocket; keep it ≥ 0.99) and **Max cut** (how deep the pocket cuts into the part
  as the photo shows it; red above 0.3 mm). Warnings are behind the **⚠ warnings** button.
- **AI clicks**: if the model missed a piece, click spots on the part (Alt+click = not part;
  click a spot again to remove it).
- **Save SVG** (Ctrl+S) writes `<photo>.svg`, the check image `_overlay_<photo>.png` (saved
  outline over the photo, segmentation in thin red) and the project `<photo>.ptoo.json`. An image
  uploaded from the browser downloads the SVG instead (no project).
- Mouse wheel zooms; space+drag (or the middle button) pans; double-click an empty spot (or
  **Fit**) fits the photo in the view.

What you see is exactly what **Save SVG** writes. Editing tools:

| Tool / key | What it does |
|---|---|
| **Select** (V) | Click a node, Shift+click to add, or drag a box. Drag nodes to move them; drag the round handles of a selected node to bend the curve. Arrow keys nudge 0.1 mm (Shift: 1 mm). |
| **Insert** (P) | Click on the outline to add a node. |
| **Measure** (M) | Drag between two points; snaps to nodes (Ctrl for free points). |
| **Holes** (H) + **Ø** | Screw holes: click a hole on the photo to add one of diameter Ø (the cut, e.g. 3.4 mm for an M3 screw to pass); it snaps to the circle the photo shows. Drag a hole to move it, click it to remove it. |
| **Heights** (Z) | Mixed heights: click ON the edge of a raised part (its outer face, e.g. a USB connector) and give its height above the paper; that face, up to where the edge turns (and, with the AI, to the end of the part the click is on), is pulled back toward the point under the camera by its own parallax. Click a diamond to remove it. Needs the camera pose from the EXIF. |
| **Pin** (K, or double-click a node) | Pins the selected nodes. |
| **Line** (L) | Straight line between the two selected nodes. |
| **Align \|** / **Align —** | Puts the selected nodes on a vertical / horizontal line. |
| **Mirror** | With a symmetry axis set, rebuilds one side as the mirror of the other; while symmetric, edits act on both sides. |
| **Rotate** | Fine rotation of the photo with the part, in degrees. |
| Del, Ctrl+Z, Ctrl+Shift+Z, Esc | Delete selected nodes, undo, redo, cancel / clear selection. |

Holes go to their own layer of the SVG (`<g id="holes">`, blue circles), so the CAD can cut
them through the floor. They follow the part when it is rotated and survive a re-run. A hole on
a face above the paper is seen spread out by parallax: when a drawing or datasheet gives the
positions, prefer them (an agent can set exact holes through MCP).

An edit only changes the curve next to it. Moved nodes, straight lines and bent handles become
**pins** (orange): a parameter change re-runs the detection and keeps them. Nodes only added or
removed are recomputed (the app asks first). **Release pins** drops all pins; **Reset edits**
goes back to the last run.

### Command line

```bash
.venv/Scripts/python -m ptoo run photo.jpg --symmetry vertical --min-dist-mm 6
```

Writes `photo.svg`, `_overlay_photo.png` (look at it before trusting the SVG) and
`photo.ptoo.json`, and prints one line of metrics:

```
POCKET 58 beziers | obj 25.25x93.38 | pocket 25.87x93.63 (clearance +0.62/+0.26) | contains 0.9999 | max cut 0.19 mm
clearance 0.17 mm per side (photo): edge 0.15, ring 0.05, scale 0.05 mm
```

Every parameter is a flag (`--help` lists them with their defaults); `--json` prints the full
result. With a project as input, flags change only those parameters and re-run keeping the pins;
the project is rewritten only with `--save-project`. `run photo.jpg` never overwrites an
existing project; `--no-project` skips writing one. Exit codes: `0` ok, `2` bad input or
parameter, `3` calibration base not found, `4` no outline detected.

### AI agents (MCP)

`python -m ptoo mcp` serves PtoO over stdio as seven tools: `ptoo_open`, `ptoo_run` (parameters,
rotation, AI clicks, height points, release pins), `ptoo_view` (the outline over the photo, with a mm grid and
numbered nodes), `ptoo_edit` (nodes and screw holes), `ptoo_status`, `ptoo_save` and `ptoo_batch` (a folder).
Nothing is written until the agent saves.

In Claude Code, put a `.mcp.json` in the PtoO folder (keep it out of git:
`.git/info/exclude`):

```json
{
  "mcpServers": {
    "ptoo": {
      "type": "stdio",
      "command": "C:/path/to/PtoO/.venv/Scripts/python.exe",
      "args": ["-m", "ptoo", "mcp"],
      "env": { "PYTHONPATH": "C:/path/to/PtoO" }
    }
  }
}
```

or, with the `claude` CLI:

```bash
claude mcp add --transport stdio --env PYTHONPATH=C:/path/to/PtoO ptoo -- C:/path/to/PtoO/.venv/Scripts/python.exe -m ptoo mcp
```

The server warns (`stale_code`) when the code on disk changed after it started: reconnect.

### Projects

`photo.ptoo.json` keeps the image (relative path), every parameter, the pins and fixed
segments, the fine rotation, the edited outline and the screw holes. `gui photo.jpg` (or `run`, or `ptoo_open`)
opens the project when it exists next to the photo.

## Parameters

The same in the app panel, the CLI (`--key-with-dashes`) and the MCP (`ptoo_run` params).

| Parameter | Default | Effect / when to change |
|---|---|---|
| `method` | `ai` | `ai` (model, no clicks), `photo` (classic segmentation; the automatic fallback), `trace` (pen-trace scan) |
| `ai_band_mm` | 1.5 | AI: how far the photo segmentation may grow the model edge outward (0 = model only) |
| `ai_edge_mm` | 1.5 | AI: how far the edge may move outward to where the color is halfway between part and paper (never inward; 0 = off) |
| `shadow` | `remove` | `off`, `remove` (colored part: keeps the rounded edge, stops at the contact shadow), `texture` (grey body with a cast shadow) |
| `val_frac` | 0.30 | pixel is part below this × paper brightness; raise (~0.7) for a grey body that comes out small |
| `humble` | `auto` | chords over edges with no visual support (orange); with AI, `auto` = off |
| `trace_smooth_mm` | 0.5 | trace: cleans hatching and wobble of the pen line |
| `level` | auto on AI and trace | straightens a part lying slightly tilted (0.2–7°, by the outline's bounding rectangle); `off` keeps the photo's angle (`photo` defaults to off) |
| `symmetry` | `none` | `vertical`, `horizontal`, `both`: mirror the silhouette about its center |
| `mask_smooth_mm` | 2.0 | smooths the silhouette before fitting |
| `mask_smooth_keep_bumps` | on | smoothing only fills dents; tabs and buttons stay |
| `shape`, `corner_radius_mm` | `off`, 0 | `rect`: exact rounded-rectangle pocket. The radius is the part's corner (e.g. from a radius gauge); the pocket corner gets the clearance on top. 0 = detect |
| `min_dist_mm` | 10 | **main lever**: smaller = more anchors = tighter pocket that contains more |
| `smooth_mm` | 2.5 | outline low-pass; lower raises *Contains*, higher removes jaggies |
| `pocket_eps_mm` | 0 | how much the pocket may cut into the part |
| `line_tol_mm`, `arc_tol_mm` | 0.3 | straight-run / arc detection (0 = off) |
| `dict_name` | `DICT_4X4_50` | must match the printed base |
| `part_length_mm`, `part_width_mm` | 0 | measured overall size of the part (caliper or drawing; 0 = not measured): the pocket is checked against it plus the clearance (`vs_measured_mm` = pocket − measurement, long and short side, ≈ 2 × clearance), and with the camera from the photo's EXIF the outline is corrected for parallax to match it. Measure the whole part, not a sub-part (a board without its connectors) |
| `part_height_mm` | 0 | measured height above the paper: a parallax correction that needs an edge higher than this is refused |
| `widest_z_mm` | 0 | without a measured length/width: height above the paper of the part's widest section; the camera sees it magnified and the outline shrinks to match (0 = unknown) |
| `parallax` | `auto` | `auto` corrects raised edges when there is a camera and a measurement or `widest_z_mm`; `off` keeps the photo as seen |
| `clearance_mm` | 0 | gap between the part and the pocket wall, per side. 0 = from the photo's precision: the edge ramp (part to paper), the guide ring fit, the scale uncertainty times half the part, and the pixel, added in quadrature (CLI: the `clearance` line; MCP: `precision_mm`). A value above 0 is used as it is |
| `base_span_mm` | 0 | caliper distance over the first 5 markers of the top row of the printed base, outer edge to outer edge (nominal 120.4 mm): corrects a printer that shrank or stretched the base (0 = trust the print) |
| `base_refs` | `auto` | `auto`: the A4 sheet edges give the printer scale (when `base_span_mm` is 0; the whole sheet on a darker table) and the printed guide ring gives the scale where the part lies (a sheet that lifts at the edges fools the markers by ~0.7 %). Keep the ring visible around the part. `off` = markers only (projects saved before this option open with it) |

| Symptom | What to do |
|---|---|
| *Contains* < 0.99 or *Max cut* > 0.3 mm | look where the warning points; lower `min_dist_mm`, or move the node out (it becomes a pin). With symmetry the photo can mislead: check with a caliper |
| a piece of the part is missing (shiny, light, thin tab), or `pocket_smaller_than_measured` | AI clicks on the missing piece (MCP: `ai_points`) |
| AI took something that is not part (shadow, cable) | Alt+click on it (MCP: a point with label 0) |
| jagged outline | raise `smooth_mm` or `mask_smooth_mm` |
| part still tilted (round part, or tilt over 7°) | `level` on, or fine-tune with Rotate |
| a stretch the fit never gets right | edit the nodes and fix the ends with Line/pins: the stretch stays literal |
| tall connectors or a raised lever leave the pocket loose on that side | **Heights** on that face with its height (MCP: `height_points`) |
| hard shadow, tall part | pen trace (`method trace`) |
| "calibration base not found" (exit 3) | base printed at 100%, every marker in the photo, right dictionary |

Warnings carry a stable code (`pocket_undercontained`, `pocket_cuts_part`,
`outline_at_image_edge`, `photo_tilted`, `pocket_smaller_than_measured`, `parallax_applied`,
`parallax_disagrees`, `height_point_off_edge`, `height_points_reduced`, `ai_fallback`, `ai_low_confidence`,
`mask_smooth_removed_bump`, …) and a message saying where and what.

## Development

```bash
.venv/Scripts/python tests/run_tests.py -q
```

`tests/golden/golden.json` pins the exact output (metrics and the SVG path hash) of 14 recipes
on the sample photos; a deliberate algorithm change rewrites it with
`.venv/Scripts/python -m tests.test_golden --write` and says why in the commit.
`tests/aibench.py` measures the AI with no clicks against real measurements of each part
(`bench/parts.json`). With [Node.js](https://nodejs.org) installed the suite also runs
`node --test tests/js/`. Rules for contributors and coding agents: [AGENTS.md](AGENTS.md).
Design (Portuguese): [docs/design.md](docs/design.md); what is left:
[docs/plano-v2.md](docs/plano-v2.md).
