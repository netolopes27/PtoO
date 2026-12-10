# PtoO — Photo to Outline

Turns a photo (or a scan of a pen trace) of a part resting on a printed ArUco calibration base
into an **SVG outline in millimeters**: the fit pocket for a custom gridfinity bin.

This is **version 2**: a local web app with live parameter preview, plus a batch command line.
The node editor of v1 is not in v2 yet. Until it lands, use the frozen
[v1](v1/README.md) (`v1/`, tag `v1-final`) when you need to move nodes by hand.

## Setup

Python 3.14, with `numpy` and `opencv-python` in a local virtual environment (nothing else is
needed: the app uses only the standard library on top of those two).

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

## 3. Get the outline

### App

```bash
.venv/Scripts/python -m ptoo gui [photo.jpg]
```

The app opens in your browser (it runs only on this computer, at `http://127.0.0.1:<port>`).

- **Open image…** (or drop a file on the view) loads a photo or a pen-trace scan.
- Pick a **preset** close to your part, then adjust the parameters: every change re-runs the
  detection and redraws the outline (cyan) over the rectified photo. The dashed magenta line is
  the silhouette the pocket was fitted to; **Mask overlay** shows the raw segmentation.
- The bar at the bottom shows the part and pocket size, the clearance and **Contains**: the
  fraction of the part inside the pocket (it must stay at 0.99 or above). Warnings about the run
  are behind the **⚠ warnings** button.
- **Save SVG** (Ctrl+S) writes `<photo>.svg` next to the photo. If the image was uploaded from
  the browser, the SVG is downloaded instead.
- Mouse wheel zooms, dragging pans, double-click (or **Fit**) fits the photo in the view.

### Command line

```bash
.venv/Scripts/python -m ptoo run photo.jpg --shadow remove --smooth-mm 2.5 --pocket-eps 0 \
    --mask-smooth-mm 2 --min-dist 4 --symmetry vertical
```

It writes `photo.svg` and `_overlay_photo.png` (the detected outline over the rectified photo:
look at it before trusting the SVG) and prints one line of metrics:

```
POCKET 24 beziers | obj 67.62x70.88 | pocket 67.68x70.95 (clearance +0.05/+0.07) | contains 0.9999 | firm 95%
```

`python -m ptoo run --help` lists every parameter (the same ones as the app panel). `--json`
prints the full result. Exit codes: `0` ok, `2` bad input or parameter, `3` calibration base not
found in the image, `4` no outline detected.

### Main parameters

| Parameter | App | CLI | Effect |
|---|---|---|---|
| Image type | Image | `--method photo\|trace` | photo segmentation or pen-trace scan |
| Shadow | Shadow | `--shadow off\|remove\|texture` | treat the cast shadow next to the part |
| Anchor spacing | Anchor spacing | `--min-dist MM` | smaller = tighter pocket, more nodes |
| Symmetry | Symmetry | `--symmetry vertical\|…` | mirror the silhouette across its center |
| Silhouette smoothing | Silhouette smoothing | `--mask-smooth-mm MM` | smooth the silhouette before fitting |
| Rounded rectangle | Declared shape | `--shape rect --corner-radius MM` | exact rounded-rectangle pocket |

## Development

```bash
.venv/Scripts/python tests/run_tests.py -q
```

The suite includes a parity check against v1 on 11 real photos (`tests/test_parity.py`) and a
run of the whole suite in a copy of the tree without `v1/`. Project rules for contributors and
coding agents: [AGENTS.md](AGENTS.md). The v2 plan and progress (pt-BR):
[docs/plano-v2.md](docs/plano-v2.md).
