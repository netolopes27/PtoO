# PtoO — Photo to Outline

Turns a photo (or a scan of a pen trace) of a part resting on a printed ArUco calibration base
into an **SVG outline in millimeters**: the fit pocket for a custom gridfinity bin.

This is **version 2**: a local web app with live parameter preview and a node editor, plus a
batch command line, both saving a project file you can reopen. Version 1 (command line only) is
kept frozen in `v1/` (tag `v1-final`) for reference.

## Setup

Python 3.11 or newer (tested on 3.14), with `numpy` and `opencv-python` in a local virtual
environment (nothing else is needed: the app uses only the standard library on top of those
two).

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt     # Linux/macOS: .venv/bin/python
```

## 1. Print the calibration base

```bash
.venv/Scripts/python -m ptoo target --out base.svg
```

Print `base.svg` on A4 at **100% scale** (no "fit to page"). The part goes on the white center;
keep every marker of the frame visible in the photo.

## 2. Photograph the part

Shoot from straight above (the taller the part, the more this matters: its top edge floats over
the paper). Even light, the whole sheet in frame. For the most accurate result, trace around the
part with a pen instead and scan the sheet (`Pen trace` in the app, `--method trace` in the CLI):
a scan has no shadow and no parallax.

If the photo segmentation does not catch the whole part (a cream or shiny part on the white
paper, a grey body), use the **AI** method (`Photo · AI` in the app, `--method ai` in the CLI):
a model finds the part, and in the app you can click several spots on it to guide it (Alt+click
marks a spot that is not part). The model (~45 MB) is downloaded and checked on first use;
`PTOO_MODEL_DIR` sets where it is kept.

## 3. Get the outline

### App

```bash
.venv/Scripts/python -m ptoo gui [photo.jpg]
```

The app opens in your browser (it runs only on this computer, at `http://127.0.0.1:<port>`).

- **Open image…** (or drop a file on the view) loads a photo or a pen-trace scan.
- A new photo starts on the **AI · general** preset: a model (MobileSAM, ~45 MB, downloaded on
  first use) finds the whole part with no clicks. Without the model (no network the first
  time) it falls back to **Photo · general** and says so. Pick another **preset** if one fits
  your part better,
  then adjust the parameters: every change re-runs the detection and redraws the outline (cyan)
  over the rectified photo. The dashed magenta line is the silhouette the pocket was fitted to;
  **Mask overlay** shows the raw segmentation.
- The bar at the bottom shows the part and pocket size, the clearance, **Contains** (the
  fraction of the part inside the pocket; it must stay at 0.99 or above) and **Max cut** (how
  deep the pocket cuts into the part as the photo shows it, before symmetry; above 0.3 mm it
  turns red and warns). Warnings about the run are behind the **⚠ warnings** button.
- **Save SVG** (Ctrl+S) writes `<photo>.svg`, the check image `_overlay_<photo>.png` (the saved
  outline over the rectified photo, with the segmentation in thin red) and the project
  `<photo>.ptoo.json` next to the photo. If the image was uploaded from the browser, the SVG is
  downloaded instead (no project).
- Mouse wheel zooms; space+drag (or the middle button) pans; double-click an empty spot (or
  **Fit**) fits the photo in the view.

#### Editing the outline

The nodes of the outline are drawn on it; what you see is exactly what **Save SVG** writes.

| Tool / key | What it does |
|---|---|
| **Select** (V) | Click a node, Shift+click to add, or drag a box. Drag nodes to move them; drag the round handles of a selected node to bend the curve. Arrow keys nudge by 0.1 mm (Shift: 1 mm). |
| **Insert** (P) | Click on the outline to add a node. |
| **Measure** (M) | Drag between two points; snaps to nodes (hold Ctrl for free points). |
| **Pin** (K, or double-click a node) | Pins the selected nodes. |
| **Line** (L) | Straight line between the two selected nodes. |
| **Align \|** / **Align —** | Puts the selected nodes on a vertical / horizontal line. |
| **Mirror** | With a symmetry axis set, rebuilds one side as the mirror image of the other. While the outline is symmetric, edits act on both sides. |
| **Rotate** | Fine rotation of the photo with the part, in degrees. |
| Del, Ctrl+Z, Ctrl+Shift+Z, Esc | Delete the selected nodes, undo, redo, cancel / clear the selection. |

An edit only changes the curve next to it; the rest stays as detected. Moved nodes, straight
lines and bent handles become **pins** (orange): when you change a parameter, the detection
re-runs and keeps them. Nodes that were only added or removed are recomputed — the app asks
before losing them. **Release pins** drops all pins; **Reset edits** goes back to the last run.

### Command line

```bash
.venv/Scripts/python -m ptoo run photo.jpg --shadow remove --smooth-mm 2.5 --pocket-eps 0 \
    --mask-smooth-mm 2 --min-dist 4 --symmetry vertical
```

It writes `photo.svg`, `_overlay_photo.png` (the saved outline in cyan and the segmentation in
thin red over the rectified photo: look at it before trusting the SVG) and the project
`photo.ptoo.json`, and prints one line of metrics:

```
POCKET 24 beziers | obj 67.62x70.88 | pocket 67.72x70.92 (clearance +0.10/+0.04) | contains 0.9999 | max cut 0.46 mm | firm 95%
```

Without options `run` uses the plain parameter defaults. `--preset NAME` starts from one of the
app presets instead (`photo_detailed` is the app's **Photo · general**), and any other option
overrides it:

```bash
.venv/Scripts/python -m ptoo run photo.jpg --preset photo_detailed --val-frac 0.68
```

### AI agents (MCP)

`python -m ptoo mcp` serves PtoO to an AI agent (Claude Code, Gemini CLI, …) as MCP tools over
stdio: the agent opens a photo, reads the metrics, looks at the outline over the photo (framed
on the part, with a mm grid and numbered nodes), changes parameters, edits nodes and saves.
Nothing is written until it saves.

In Claude Code (desktop app or CLI), create a `.mcp.json` in the PtoO folder (it applies to this
project only; `PYTHONPATH` points to the PtoO folder, which is not installed in the venv):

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

The server shows up in the next session opened in the project, after you approve it. The file
holds paths of your machine: keep it out of git by adding `.mcp.json` to `.git/info/exclude`.
With the `claude` CLI installed, the same registration without a file is:

```bash
claude mcp add --transport stdio --env PYTHONPATH=C:/path/to/PtoO ptoo -- C:/path/to/PtoO/.venv/Scripts/python.exe -m ptoo mcp
```

### Projects

A project (`photo.ptoo.json`, next to the photo) keeps everything needed to get the same outline
again: the image, every parameter, the pins and fixed segments, the fine rotation and the edited
outline itself. Paths inside it are relative, so the folder can be moved.

- `python -m ptoo gui photo.ptoo.json` — or just `gui photo.jpg` when the project exists — opens
  the app exactly where you left it.
- `python -m ptoo run photo.ptoo.json` writes the SVG of the saved outline. Parameter flags
  change only those parameters and re-run the detection keeping the pins and fixed segments;
  the project itself is left unchanged unless you pass `--save-project`.
- `python -m ptoo run photo.jpg` never overwrites an existing project (it prints a note);
  `--no-project` skips writing one.

`python -m ptoo run --help` lists every parameter and preset (the same as the app panel). `--json`
prints the full result. Exit codes: `0` ok, `2` bad input or parameter, `3` calibration base not
found in the image, `4` no outline detected.

### Main parameters

| Parameter | App | CLI | Effect |
|---|---|---|---|
| Image type | Image | `--method photo\|trace\|ai` | photo segmentation, pen-trace scan or AI on the photo |
| Shadow | Shadow | `--shadow off\|remove\|texture` | treat the cast shadow next to the part |
| Anchor spacing | Anchor spacing | `--min-dist MM` | smaller = tighter pocket, more nodes |
| Symmetry | Symmetry | `--symmetry vertical\|…` | mirror the silhouette across its center |
| Silhouette smoothing | Silhouette smoothing | `--mask-smooth-mm MM` | smooth the silhouette before fitting |
| Rounded rectangle | Declared shape | `--shape rect --corner-radius MM` | exact rounded-rectangle pocket |

## Development

```bash
.venv/Scripts/python tests/run_tests.py -q
```

The suite includes parity checks against v1 on real photos — same metrics and byte-identical
SVG paths, with and without v1 adjustment files (`tests/test_parity*.py`) — and a run of the
whole suite in a copy of the tree without `v1/`. If [Node.js](https://nodejs.org)
is installed it also runs `node --test tests/js/`, which checks the app's JavaScript copy of the
edit geometry (`ptoo/web/curve.js`) against the Python reference with the shared vectors in
`tests/golden/editcurve_vectors.json`. Project rules for contributors and
coding agents: [AGENTS.md](AGENTS.md). Documentation in Portuguese: the user manual
([docs/manual.md](docs/manual.md)), the design ([docs/design.md](docs/design.md)), the history
([docs/historico.md](docs/historico.md)) and the plan for what is left
([docs/plano-v2.md](docs/plano-v2.md)).
