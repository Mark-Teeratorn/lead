#!/usr/bin/env python3
"""Figure 1 of the paper, in the shared style (scripts/paper/figure_style.py): (a) the model on one real input;
(b) the bridge controller on one logged closed-loop step.
Everything shown comes from stored data; nothing is generated or drawn by hand except the boxes and arrows.
Panel (a) uses state 7 of the same-input replay (the "typical state" of Figure 2):
  * camera frames and the 16 sampled plans of each 6,400-sample checkpoint: the re-run of the replay
    (/mnt/disk2/r4_sameinput/qualitative/plans/<name>_state7.npz, scripts/evaluation/run_same_input_qualitative.sh);
    the frames are checked against the dataset loader below;
  * scene, speed, command and the reasoning sentence the model wrote: outputs/same_input/<name>.jsonl;
  * ego history: the dataset loader of Alpamayo 1.5 on the validation clip (alpamayo1_5.load_physical_aiavdataset, as in
    scripts/evaluation/same_input_replay.py);
  * token counts: the model's own processor and prompt (alpamayo1_5.helper), applied to the same frames and command;
  * vehicle size and the front camera's calibration: the clip's calibration tables; the camera's height above the road from
    the recording rig (lead2alpa alpamayo_rig.py). The plan is drawn on the picture with the pinhole model of the CARLA
    render, checked against the stored f-theta polynomial (within 2 px), and only above the bonnet.
Plans are numbered 1-16 by extent L as in Figure 2; panel (a) shows plan 16 of Balanced-6400.
Panel (b) works through one logged closed-loop step of Balanced-6400 (rule in example_step): target point, heading
error, the two PID controllers of CARLA and the bridge's smoothing, computed with replay_commands in
scripts/paper/bridge_controller_targets.py. scripts/paper/check_bridge_controller_port.py checks the deterministic part
against the original lines of the bridge and reports how often the full replay matches the logged commands.
Run with the FlashDrive virtual environment (it has the dataset loader and the processor; CPU only):
  HF_HUB_OFFLINE=1 /home/aimslab/flashdrive/.venv/bin/python scripts/paper/make_pipeline_figures.py
Writes docs/figures/revision/figure_1.png and docs/provenance/pipeline_figure_values.json.
"""
import contextlib
import importlib.util
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/paper"))
from bridge_controller_targets import controller_targets, replay_commands  # noqa: E402

STATE = 7
DS = Path("/mnt/disk2/r4_sameinput/ds")
PLANS = Path("/mnt/disk2/r4_sameinput/qualitative/plans")
OUT = ROOT / "docs/figures/revision"
VALUES = ROOT / "docs/provenance/pipeline_figure_values.json"
FRONT = "camera_front_wide_120fov"
RIG = Path("/home/aimslab/lead2alpa/lead_integration/scripts/alpamayo/alpamayo_rig.py")   # CARLA mount of the recording rig
CLOSED_LOOP = ROOT / "outputs/local_evaluation"
MODELS = [("Golden-6400-Full", "Balanced-6400", "#0072B2"), ("Flooded-6400-Matched-Full", "Hazard-heavy-6400", "#D55E00")]
import figure_style  # noqa: E402  (scripts/paper is on sys.path above)
FS = figure_style.size_for(1)            # text prints at the size of Figure 5's labels
SM = figure_style.SMALL * FS
figure_style.apply(FS)


# ------------------------------------------------------------------------------------------------ data
def load_state():
    import pandas as pd
    import torch
    import physical_ai_av
    from alpamayo1_5 import helper
    from alpamayo1_5.load_physical_aiavdataset import load_physical_aiavdataset
    from alpamayo1_5.models import base_model as bm
    import flashdrive

    rec = {m: next(json.loads(l) for l in open(ROOT / f"outputs/same_input/{m}.jsonl") if json.loads(l)["state"] == STATE)
           for m, _, _ in MODELS}
    meta = rec[MODELS[0][0]]
    cot_rec = dict(rec)
    for m in ("Balanced-6400-Full",):                       # the paper's Decoupling-6400 (dataset name in the file)
        cot_rec[m] = next(json.loads(l) for l in open(ROOT / f"outputs/same_input/{m}.jsonl") if json.loads(l)["state"] == STATE)
    cots = {m: sorted(set(r.get("cot") or [])) for m, r in cot_rec.items()}
    npz = {m: np.load(PLANS / f"{m}_state{STATE}.npz") for m, _, _ in MODELS}
    images = npz[MODELS[0][0]]["images"]
    assert all(np.array_equal(npz[m]["images"], images) for m in npz), "frames differ between checkpoints"
    cams = [int(c) for c in npz[MODELS[0][0]]["camera_indices"]]
    assert cams == [0, 1, 2, 6], cams

    class LocalAVDI(physical_ai_av.PhysicalAIAVDatasetInterface):
        def __init__(self, root):
            self.root = Path(root)
            df = pd.read_csv(self.root / "features.csv", index_col="feature")
            df["clip_files_in_zip"] = df["clip_files_in_zip"].map(json.loads, na_action="ignore")
            self.features = physical_ai_av.dataset.Features(df)
            self.clip_index = pd.read_parquet(self.root / "clip_index.parquet")

        @contextlib.contextmanager
        def open_file(self, filename, maybe_stream=False):
            with open(self.root / filename, "rb") as f:
                yield f

    d = load_physical_aiavdataset(meta["clip_id"], t0_us=int(meta["t0"]), num_frames=4, avdi=LocalAVDI(DS), maybe_stream=False)
    assert np.array_equal(d["image_frames"].numpy().reshape(images.shape), images), "stored frames differ from the loader"
    history = d["ego_history_xyz"].numpy().reshape(-1, 3)
    future = d["ego_future_xyz"].numpy().reshape(-1, 3)

    # token counts with the model's own processor and prompt (as the model server builds them)
    mc = flashdrive.resolve_model_class("z-lab/Alpamayo-1.5-10B")
    cls = next(c for c in vars(bm).values() if isinstance(c, type) and "_build_tokenizer" in vars(c))
    tok = cls._build_tokenizer(cls.__new__(cls), mc.config_class.from_pretrained("z-lab/Alpamayo-1.5-10B"))
    proc = helper.get_processor(tok)
    msgs = helper.create_message(torch.from_numpy(images), nav_text=meta["nav_text"], num_frames_per_camera=4,
                                 camera_indices=torch.tensor(cams))
    inp = proc.apply_chat_template(msgs, tokenize=True, add_generation_prompt=False, continue_final_message=True,
                                   return_dict=True, return_tensors="pt")
    ids = inp["input_ids"][0]
    n_img = int((ids == proc.tokenizer.convert_tokens_to_ids("<|image_pad|>")).sum())
    n_hist = int((ids == proc.tokenizer.convert_tokens_to_ids("<|traj_history|>")).sum())
    grid = inp["image_grid_thw"].tolist()
    assert len(set(map(tuple, grid))) == 1, grid
    _, gh, gw = grid[0]

    clip = meta["clip_id"]
    chunk = int(pd.read_parquet(DS / "clip_index.parquet").loc[clip, "chunk"])
    veh = pd.read_parquet(DS / f"calibration/vehicle_dimensions/vehicle_dimensions.chunk_{chunk:04d}.parquet").loc[clip]
    ext = pd.read_parquet(DS / f"calibration/sensor_extrinsics/sensor_extrinsics.chunk_{chunk:04d}.parquet").loc[clip].loc[FRONT]
    intr = pd.read_parquet(DS / f"calibration/camera_intrinsics/camera_intrinsics.chunk_{chunk:04d}.parquet").loc[clip].loc[FRONT]
    spec = importlib.util.spec_from_file_location("alpamayo_rig", RIG)
    rig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rig)
    _, carla_pos, _, hfov = rig.ALPAMAYO_RIG[FRONT]
    camera = {"q_xyzw": [float(ext[k]) for k in ("qx", "qy", "qz", "qw")], "t": [float(ext[k]) for k in ("x", "y", "z")],
              "height_above_ground": float(carla_pos[2]), "hfov_deg": float(hfov), "width": int(intr["width"]),
              "height": int(intr["height"]), "cx": float(intr["cx"]), "cy": float(intr["cy"]),
              "fw_poly": [float(intr[f"fw_poly_{k}"]) for k in range(5)]}

    plans = {m: npz[m]["pred_xyz"] for m, _, _ in MODELS}
    return {"meta": meta, "cots": cots, "images": images.reshape(4, 4, 3, *images.shape[-2:]), "history": history,
            "future": future, "plans": plans, "speed": float(meta["speed_mps"]),
            "tokens": {"total": int(len(ids)), "image": n_img, "per_image": n_img // images.shape[0], "history": n_hist,
                       "other": int(len(ids)) - n_img - n_hist, "patch_grid": [int(gh), int(gw)],
                       "resized_px": [int(gh) * 16, int(gw) * 16]},
            "vehicle": {k: float(veh[k]) for k in ("length", "width", "rear_axle_to_bbox_center")}, "camera": camera}


# ------------------------------------------------------------------------------------------------ drawing helpers
class Canvas:
    """A background axes in inches (origin bottom left) on which boxes, arrows and image insets are placed.

    check() lists every text that leaves its box or the figure, and every pair of overlapping texts."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.fig = plt.figure(figsize=(w, h))
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, w)
        self.ax.set_ylim(0, h)
        self.ax.axis("off")
        self.boxed = []          # (text artist, (x0, y0, x1, y1) in inches)

    def text(self, x, y, s, inside=None, **kw):
        kw.setdefault("fontsize", FS)
        t = self.ax.text(x, y, s, **kw)
        if inside:
            self.boxed.append((t, inside))
        return t

    def box(self, x, yc, w, h, s, fc="white", fs=FS):
        self.ax.add_patch(FancyBboxPatch((x, yc - h / 2), w, h, boxstyle="round,pad=0,rounding_size=0.06", fc=fc, ec="black",
                                         lw=1.0))
        self.text(x + w / 2, yc, s, ha="center", va="center", fontsize=fs, linespacing=1.3, inside=(x, yc - h / 2, x + w, yc + h / 2))

    def arrow(self, a, b, label=None, fs=SM):
        self.ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=12, color="black", lw=1.0, shrinkA=0, shrinkB=0))
        if label:
            self.text((a[0] + b[0]) / 2, max(a[1], b[1]) + 0.06, label, ha="center", va="bottom", fontsize=fs, linespacing=1.15)

    def inset(self, x, y, w, h):
        return self.fig.add_axes([x / self.w, y / self.h, w / self.w, h / self.h])

    def check(self, name):
        self.fig.canvas.draw()
        r = self.fig.canvas.get_renderer()
        dpi = self.fig.dpi
        problems = []
        texts = [t for a in self.fig.axes for t in a.findobj(matplotlib.text.Text)
                 if t.get_visible() and t.get_text().strip() and t.get_window_extent(r).width > 0]
        ext = {id(t): t.get_window_extent(r) for t in texts}
        W, H = self.w * dpi, self.h * dpi
        for t in texts:
            e = ext[id(t)]
            if e.x0 < -0.5 or e.y0 < -0.5 or e.x1 > W + 0.5 or e.y1 > H + 0.5:
                problems.append(f"outside the figure: {t.get_text()!r}")
        pad = 0.04 * dpi
        for t, (x0, y0, x1, y1) in self.boxed:
            e = ext[id(t)]
            if e.x0 < x0 * dpi + pad or e.x1 > x1 * dpi - pad or e.y0 < y0 * dpi + pad / 2 or e.y1 > y1 * dpi - pad / 2:
                problems.append(f"leaves its box: {t.get_text()!r}")
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                a, b = ext[id(texts[i])], ext[id(texts[j])]
                if a.x0 < b.x1 - 1 and b.x0 < a.x1 - 1 and a.y0 < b.y1 - 1 and b.y0 < a.y1 - 1:
                    problems.append(f"overlap: {texts[i].get_text()!r} / {texts[j].get_text()!r}")
        print(f"{name}: {len(texts)} texts, {len(problems)} layout problems")
        for p in problems:
            print("   ", p)
        return problems


def sorted_plans(P):
    """Plans sorted by extent L, as in Figure 2 (plan 1 = shortest)."""
    L = np.linalg.norm(np.diff(P[..., :2], axis=1), axis=-1).sum(1)
    order = np.argsort(L, kind="stable")
    return P[order], L[order]


def draw_car(ax, veh):
    """Footprint to scale in the rear-axle frame; x forward (drawn upwards), y left (drawn to the left)."""
    front = veh["rear_axle_to_bbox_center"] + veh["length"] / 2
    rear = veh["rear_axle_to_bbox_center"] - veh["length"] / 2
    ax.add_patch(Rectangle((-veh["width"] / 2, rear), veh["width"], front - rear, fc="0.92", ec="0.45", lw=0.8, zorder=1))
    return front


def project_to_camera(points_rig, cam):
    """Rig-frame points (x forward, y left, z up; metres) -> pixel coordinates of the front camera.

    Pinhole model of the CARLA render (horizontal field of view hfov, principal point cx, cy); the stored f-theta
    polynomial of the same camera is used as a check. Returns u, v, depth and the largest pinhole/f-theta difference."""
    x, y, z, w = cam["q_xyzw"]
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])   # camera (OpenCV) -> rig
    pc = (np.asarray(points_rig, float) - np.asarray(cam["t"])) @ R
    f = (cam["width"] / 2) / np.tan(np.radians(cam["hfov_deg"] / 2))
    u = cam["cx"] + f * pc[:, 0] / pc[:, 2]
    v = cam["cy"] + f * pc[:, 1] / pc[:, 2]
    rho = np.hypot(pc[:, 0], pc[:, 1])
    r = sum(c * np.arctan2(rho, pc[:, 2]) ** k for k, c in enumerate(cam["fw_poly"]))
    uf = cam["cx"] + r * pc[:, 0] / np.maximum(rho, 1e-9)
    vf = cam["cy"] + r * pc[:, 1] / np.maximum(rho, 1e-9)
    return u, v, pc[:, 2], np.hypot(u - uf, v - vf)


def hood_row(img_chw, col, ref_rows=(340, 380), frac=0.65):
    """First image row of the bonnet in a column: every row from there down is darker than `frac` times the road just
    above it (rows `ref_rows`). The bonnet hides the road below this row."""
    lum = img_chw.astype(float).mean(0)[:, col - 3:col + 4].mean(1)
    below = lum < frac * np.median(lum[ref_rows[0]:ref_rows[1]])
    from_here_down = np.flip(np.cumprod(np.flip(below))).astype(bool)
    return int(np.argmax(from_here_down))


# ------------------------------------------------------------------------------------------------ box styles
STYLE = {"input": ("white", "#8C8C8C"), "frozen": ("#EAF0F7", "#5D7B9C"), "tuned": ("#FBEFD5", "#C08A1E"),
         "ctrl": ("white", "#7A7A7A"), "out": ("#F1F1F1", "#7A7A7A")}
ARROW = "#3A3A3A"
SUB = "#3F3F3F"


def box2(C, x, yc, w, h, title, sub=None, kind="ctrl", fs_title=FS, fs_sub=SM, gap=0.03):
    """Rounded box with a bold title and smaller detail lines, both centred; style by kind."""
    fc, ec = STYLE[kind]
    C.ax.add_patch(FancyBboxPatch((x, yc - h / 2), w, h, boxstyle="round,pad=0,rounding_size=0.08", fc=fc, ec=ec, lw=1.1, zorder=1))
    inside = (x, yc - h / 2, x + w, yc + h / 2)
    if sub:
        n = sub.count("\n") + 1
        shift = 0.075 * n
        C.text(x + w / 2, yc + shift + gap, title, ha="center", va="center", fontsize=fs_title, weight="bold", inside=inside)
        C.text(x + w / 2, yc + shift - gap - 0.09, sub, ha="center", va="top", fontsize=fs_sub, color=SUB, linespacing=1.25,
               inside=inside)
    else:
        C.text(x + w / 2, yc, title, ha="center", va="center", fontsize=fs_title, weight="bold", inside=inside)


def arrow2(C, a, b, label=None, fs=SM, rad=0.0, dy=0.05):
    C.ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=11, color=ARROW, lw=1.1, shrinkA=0, shrinkB=0,
                                   connectionstyle=f"arc3,rad={rad}", zorder=2))
    if label:
        C.text((a[0] + b[0]) / 2, max(a[1], b[1]) + dy, label, ha="center", va="bottom", fontsize=fs, color=SUB, linespacing=1.15)


def legend_swatches(C, x, y, items):
    for k, (kind, label) in enumerate(items):
        fc, ec = STYLE[kind]
        C.ax.add_patch(FancyBboxPatch((x, y - 0.05), 0.2, 0.12, boxstyle="round,pad=0,rounding_size=0.03", fc=fc, ec=ec, lw=1.0))
        C.text(x + 0.26, y + 0.01, label, va="center", fontsize=SM, color=SUB)
        x += 0.26 + 0.075 * len(label) + 0.25


# ------------------------------------------------------------------------------------------------ panel: the model
def draw_model(C, S, y0, header=None):
    """Model panel with its bottom at y0 (height 2.55)."""
    if header:
        C.text(0.05, y0 + 2.5, header, va="center", fontsize=FS, weight="bold")
    tw, gap = 1.0, 0.05
    th = tw * 9 / 16
    top = y0 + 2.18
    for k in range(4):
        r, c = divmod(k, 2)
        ax = C.inset(0.05 + c * (tw + gap), top - (r + 1) * th - r * gap, tw, th)
        ax.imshow(np.transpose(S["images"][k, 3], (1, 2, 0)), interpolation="lanczos")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_color("#8C8C8C")
    C.text(0.05, top + 0.12, "4 cameras × 4 frames, 0.1 s apart", va="center", fontsize=SM, color=SUB)
    gw = 2 * tw + gap
    yh, yc_cmd, bh_in = y0 + 0.6, y0 + 0.2, 0.34
    box2(C, 0.05, yh, gw, bh_in, "ego history: 16 poses, 1.5 s", kind="input", fs_title=SM)
    box2(C, 0.05, yc_cmd, gw, bh_in, f"command: “{S['meta']['nav_text']}”", kind="input", fs_title=SM)

    yc = top - th - gap / 2                      # centre line of the model row
    box2(C, 2.38, yc, 0.8, 0.8, "ViT", "vision\nencoder", kind="frozen")
    arrow2(C, (0.05 + gw + 0.04, yc), (2.38, yc))
    lx, lw_, lb, lt = 3.62, 1.35, y0 + 0.03, yc + 0.5
    box2(C, lx, (lb + lt) / 2, lw_, lt - lb, "language model", "4-bit weights,\n8-bit activations", kind="frozen")
    arrow2(C, (3.18, yc), (lx, yc), "tokens")
    arrow2(C, (0.05 + gw, yh), (lx, yh))
    arrow2(C, (0.05 + gw, yc_cmd), (lx, yc_cmd))
    cot = S["cots"][MODELS[0][0]]
    assert all(c == cot for c in S["cots"].values()) and len(cot) == 1, S["cots"]
    w = cot[0].split()
    C.text(lx + lw_ / 2, lt + 0.06, "writes: “" + " ".join(w[:4]) + "\n" + " ".join(w[4:]) + "”", ha="center", va="bottom",
           fontsize=SM, style="italic", color=SUB, linespacing=1.15)
    ex = 5.55
    box2(C, ex, yc, 1.3, 0.8, "action expert", "flow matching,\n8 Euler steps,\n4 evaluations", kind="tuned")
    arrow2(C, (lx + lw_, yc), (ex, yc), "KV cache")
    ux = 7.4
    box2(C, ux, yc, 0.9, 0.8, "unicycle", "integration\nfrom $v_0$", kind="ctrl")
    arrow2(C, (ex + 1.3, yc), (ux, yc))
    C.text((ex + 1.3 + ux) / 2, yc - 0.06, "64 ×\n($a$, $\\kappa$)", ha="center", va="top", fontsize=SM, color=SUB, linespacing=1.15)
    arrow2(C, (ux + 0.9, yc), (8.52, yc))

    m, name, color = MODELS[0]
    Ps, Ls = sorted_plans(S["plans"][m])
    p, La = Ps[-1], float(Ls[-1])
    cam, img = S["camera"], S["images"][1, 3]
    ground = p.copy()
    ground[:, 2] = cam["t"][2] - cam["height_above_ground"]
    u, v, depth, diff = project_to_camera(ground, cam)
    hood = hood_row(img, int(cam["cx"]))
    seen = (depth > 0.5) & (v < hood) & (u >= 0) & (u < cam["width"])
    assert 390 < hood < 470 and seen.sum() > 10, (hood, seen.sum())
    assert diff[seen].max() < 2.0, diff[seen].max()
    iw = 1.88
    ih = iw * 9 / 16
    ax = C.inset(8.53, yc - ih / 2, iw, ih)
    ax.imshow(np.transpose(img, (1, 2, 0)), interpolation="lanczos")
    ax.plot(u[seen], v[seen], "o", ms=1.5, color=color)
    ax.set_xlim(0, cam["width"])
    ax.set_ylim(cam["height"], 0)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_color("#8C8C8C")
    C.text(8.53, yc + ih / 2 + 0.05, "64 waypoints, 0.1 s apart", va="bottom", fontsize=SM, weight="bold")
    C.text(8.53, yc - ih / 2 - 0.05, f"plan 16 of 16, $L$ = {La:.1f} m", va="top", fontsize=SM, color=SUB)
    legend_swatches(C, ex - 0.1, y0 + 0.15, [("frozen", "frozen"), ("tuned", "fine-tuned")])
    return {"plan": f"{name}, plan 16 of 16 (sorted by L)", "L": La, "waypoints_visible": int(seen.sum()), "hood_row": int(hood),
            "max_pinhole_ftheta_px": float(diff[seen].max())}


# ------------------------------------------------------------------------------------------------ panel: the controller
def example_step(tag="model_matrix_golden_6400_full"):
    """The worked example: in the first default pass of Balanced-6400, routes in ascending order, the first step that is
    turning (bridge rule), above 3 m/s, with a heading error of 0.15-0.6 rad, a target speed at least 3 km/h above the
    current speed, the gate open, and replayed commands within 0.01 of the logged ones."""
    dirs = sorted(CLOSED_LOOP.glob(f"{tag}_[0-9]*"), key=lambda p: int(p.name.rsplit("_", 1)[1]))
    for d in dirs:
        rows = [json.loads(line) for line in open(d / "predicted_trajectories.jsonl")]
        rows = [r for r in rows if r.get("pred_waypoints") is not None and len(r["pred_waypoints"]) >= 5]
        rep = replay_commands((np.asarray(r["pred_waypoints"], float), float(r["speed"])) for r in rows)
        for r, o in zip(rows, rep):
            logged = np.array([r["steer"], r["throttle"], r["brake"]])
            if (r["speed"] >= 3.0 and o["turning"] and 0.15 <= abs(o["alpha_rad"]) <= 0.6 and not o["gate"]
                    and o["speed_error_kmh"] >= 3.0 and np.abs(np.array([o["steer"], o["throttle"], o["brake"]]) - logged).max() < 0.01):
                return {"route": int(d.name.rsplit("_", 1)[1]), "step": int(r["step"]), "speed_mps": float(r["speed"]),
                        "plan": np.asarray(r["pred_waypoints"], float), "replay": o,
                        "logged": {"steer": float(r["steer"]), "throttle": float(r["throttle"]), "brake": float(r["brake"])}}
    raise RuntimeError("no example step")


def draw_controller(C, E, y0, header=None):
    """Controller panel with its bottom at y0 (height 3.2)."""
    o, p, v = E["replay"], E["plan"], E["speed_mps"]
    color = MODELS[0][2]
    fv = SM
    if header:
        C.text(0.05, y0 + 3.12, header, va="center", fontsize=FS, weight="bold")
    C.text(0.05, y0 + 2.86, "64 waypoints, 0.1 s apart", va="center", fontsize=SM, weight="bold")
    C.text(0.05, y0 + 2.68, f"{MODELS[0][1]}, route {E['route']}, {3.6 * v:.1f} km/h", va="center", fontsize=fv, color=SUB)
    ax = C.inset(0.45, y0 + 0.42, 1.35, 2.1)
    k = o["target_idx"]
    ax.plot(-p[:, 1], p[:, 0], "o", ms=1.7, color=color, zorder=3)
    ax.plot(-p[:k + 1, 1], p[:k + 1, 0], "-", lw=2.2, color=color, alpha=0.4, zorder=2)
    tx, ty = o["target_xy"]
    ax.plot([0, -ty], [0, tx], "--", color="black", lw=0.9, zorder=2)
    ax.plot([0, 0], [0, 6.0], color="0.5", lw=0.9, zorder=1)
    ax.plot(-ty, tx, marker="x", ms=7, mew=1.5, color="black", zorder=4)
    ax.add_patch(matplotlib.patches.FancyArrow(0, -1.0, 0, 0.9, width=0.3, head_width=0.8, head_length=0.6,
                                               length_includes_head=True, color="0.3", zorder=4))
    arc = np.linspace(0, -o["alpha_rad"], 30)
    ax.plot(3.6 * np.sin(-arc), 3.6 * np.cos(arc), color="black", lw=1.1)
    ax.text(-0.15, 3.65, r"$\alpha$", fontsize=FS, ha="right", va="bottom")
    ax.text(-ty + 0.4, tx, f"$k$ = {k + 1}", fontsize=fv, ha="left", va="center")
    ax.set_xlim(-3.2, 3.2)
    ax.set_ylim(-1.5, 8.5)
    ax.set_aspect("equal")
    ax.set_xticks([-3, 0, 3])
    ax.set_xticklabels(["3", "0", "3"])
    ax.set_yticks([0, 4, 8])
    ax.set_xlabel("left | right (m)", fontsize=SM, labelpad=1)
    ax.set_ylabel("forward (m)", fontsize=SM, labelpad=1)
    ax.tick_params(labelsize=SM)

    ym, pw = y0 + 1.64, 1.55
    arrow2(C, (1.88, ym), (2.05, ym))
    box2(C, 2.05, ym, pw, 1.0, "path length", "$s_k$ from waypoint 1 to $k$\n$t_k$ = 0.1$k$ s,  $L$ = $s_{64}$", kind="ctrl")
    C.text(2.05 + pw / 2, ym - 0.56, f"$L$ = {o['L']:.1f} m", ha="center", va="top", fontsize=fv, color=color)
    rows = {
        y0 + 2.42: [("target point", "first $k$ with $s_k$ ≥ $\\ell$\n$\\ell$ = 5 + 0.4$v$ m\n(turns 5.5 + 0.3$v$),\n$v$ = speed in m/s",
                     f"$\\ell$ = {o['lookahead_m']:.1f} m → $k$ = {k + 1}"),
                    ("heading error $\\alpha$", "angle from the car's\nheading to the target\n(in radians)",
                     f"$\\alpha$ = {np.degrees(o['alpha_rad']):.1f}° ({o['alpha_rad']:.3f} rad)"),
                    ("steering PID", "$s$ = 1.95$\\alpha$ + 0.05Σ$\\alpha$Δ$t$\n+ 0.2Δ$\\alpha$/Δ$t$, clipped to ±1\nΣ over the last 10 steps\n|Δ$s$| ≤ 0.1 per step, |$s$| ≤ 0.8",
                     f"$s$ = {o['steer_pid']:.2f} → {o['steer_limited']:.2f} (limits)")],
        y0 + 0.86: [("planned speed", "$v_p$ = $s_k$ / $t_k$\nat the target point\n(lowered if the plan\nslows within 2.5 s)",
                     f"$v_p$ = {o['v_planned_kmh']:.1f} km/h"),
                    ("target speed $v^{\\!*}$", "≤ 3.6√(2·1.8·$L$) km/h,\ncurve limit, 35 km/h;\n0 if the gate holds",
                     f"$v^{{\\!*}}$ = {o['target_speed_kmh']:.1f} km/h, car {3.6 * v:.1f}"),
                    ("speed PID", "$u$ = 1.0$e$ + 0.05Σ$e$Δ$t$\nclipped to ±1; Σ: last 10 steps\n$e$ = $v^{\\!*}$ − $v$ in km/h\nthrottle ≤ 0.6; brake if $u$ < 0",
                     f"$e$ = {o['speed_error_kmh']:.1f} → $u$ = {o['u']:.1f} → throttle {o['throttle_pid']:.1f}")],
    }
    x0, gap, bws, bh = 3.8, 0.17, (1.3, 1.45, 1.9), 1.12
    for yc, boxes in rows.items():
        arrow2(C, (2.05 + pw, ym + (0.25 if yc > ym else -0.25)), (x0, yc))
        x = x0
        for k_, ((title, rule, val), bw) in enumerate(zip(boxes, bws)):
            box2(C, x, yc, bw, bh, title, rule, kind="ctrl", fs_sub=SM)
            C.text(x + bw / 2, yc - bh / 2 - 0.05, val, ha="center", va="top", fontsize=fv, color=color)
            if k_ < len(boxes) - 1:
                arrow2(C, (x + bw, yc), (x + bw + gap, yc))
            x += bw + gap
        xe = x - gap
    xs, sw = xe + 0.18, 10.43 - xe - 0.18
    box2(C, xs, ym, sw, 1.5, "output", "gate holds:\nthrottle 0,\nbrake ≥ 0.45\nstarting torque:\nthrottle ≥ 0.35\nsmoothed, to CARLA", kind="out")
    for yc in rows:
        arrow2(C, (xe, yc), (xs, ym + (0.3 if yc > ym else -0.3)))
    L = E["logged"]
    C.text(xs + sw / 2, ym - 0.8, f"steer {o['steer']:.2f}\nthrottle {o['throttle']:.2f}\n(logged {L['steer']:.2f}, {L['throttle']:.2f})",
           ha="center", va="top", fontsize=fv, color=color, linespacing=1.15)


def controller_values(E):
    o = E["replay"]
    return {"rule": " ".join(example_step.__doc__.split("The worked example: ")[1].split()), "route": E["route"],
            "step": E["step"], "speed_mps": E["speed_mps"], "logged": E["logged"],
            "replay": {k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in o.items()}}


# ------------------------------------------------------------------------------------------------ figures
def fig_merged(S, E=None):
    E = E or example_step()
    C = Canvas(10.45, 6.0)
    model = draw_model(C, S, 3.32, header=f"(a) The model (Alpamayo 1.5) at one control step (replay state {STATE})")
    C.ax.plot([0.05, 10.4], [3.28, 3.28], color="#C8C8C8", lw=0.8)
    draw_controller(C, E, 0.0, header="(b) The controller at every step (20 Hz), on one logged step")
    problems = C.check("figure 1")
    C.fig.savefig(OUT / "figure_1.png", dpi=300, metadata={"Software": None})
    plt.close(C.fig)
    return {"model": model, "controller": controller_values(E), "layout_problems": problems}


def main():
    S = load_state()
    E = example_step()
    out = {"state": STATE, "clip_id": S["meta"]["clip_id"], "scenario": S["meta"]["scenario"], "speed_mps": S["speed"],
           "nav_text": S["meta"]["nav_text"], "reasoning": S["cots"], "tokens": S["tokens"], "vehicle": S["vehicle"],
           "camera": S["camera"], "history_max_abs_xy_m": float(np.abs(S["history"][:, :2]).max()),
           "figure_1": fig_merged(S, E)}
    VALUES.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float) + "\n")
    print("figure_1 layout problems:", out["figure_1"]["layout_problems"])


if __name__ == "__main__":
    main()
