#!/usr/bin/env python3
"""Figures 1 and 2 of the paper, in the shared style (scripts/paper/figure_style.py).

Figure 1: (a) the model on one real input; (b) the bridge controller on one logged closed-loop step.
Figure 2: the controller in closed loop over 20 s of a logged run.
Everything shown comes from stored data; nothing is generated or drawn by hand except the boxes and arrows.
Panel (a) uses state 7 of the same-input replay (the "typical state" of Figure 3):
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
Plans are numbered 1-16 by extent L as in Figure 3; panel (a) shows plan 16 of Balanced-6400.
Panel (b) works through one logged closed-loop step of Balanced-6400 (rule in example_step): target point, heading
error, the two PID controllers of CARLA and the bridge's smoothing, computed with replay_commands in
scripts/paper/bridge_controller_targets.py. scripts/paper/check_bridge_controller_port.py checks the deterministic part
against the original lines of the bridge and reports how often the full replay matches the logged commands.
Figure 2 shows the logged plans, speed, throttle and brake of the first default pass
(outputs/local_evaluation/<tag>_<route>/predicted_trajectories.jsonl) around the first stop-and-start event of
Hazard-heavy-6400 by route number (rule in gate_events); the gated steps are recomputed with the same port.

Run with the FlashDrive virtual environment (it has the dataset loader and the processor; CPU only):
  HF_HUB_OFFLINE=1 /home/aimslab/flashdrive/.venv/bin/python scripts/paper/make_pipeline_figures.py
Writes docs/figures/revision/figure_1.png, figure_2.png and docs/provenance/pipeline_figure_values.json.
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
FS = figure_style.FS
figure_style.apply()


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
    cots = {m: sorted(set(r.get("cot") or [])) for m, r in rec.items()}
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

    def arrow(self, a, b, label=None, fs=FS - 1):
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


def box2(C, x, yc, w, h, title, sub=None, kind="ctrl", fs_title=FS - 0.8, fs_sub=FS - 1.7, gap=0.03):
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


def arrow2(C, a, b, label=None, fs=FS - 1.8, rad=0.0, dy=0.05):
    C.ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=11, color=ARROW, lw=1.1, shrinkA=0, shrinkB=0,
                                   connectionstyle=f"arc3,rad={rad}", zorder=2))
    if label:
        C.text((a[0] + b[0]) / 2, max(a[1], b[1]) + dy, label, ha="center", va="bottom", fontsize=fs, color=SUB, linespacing=1.15)


def legend_swatches(C, x, y, items):
    for k, (kind, label) in enumerate(items):
        fc, ec = STYLE[kind]
        C.ax.add_patch(FancyBboxPatch((x, y - 0.05), 0.2, 0.12, boxstyle="round,pad=0,rounding_size=0.03", fc=fc, ec=ec, lw=1.0))
        C.text(x + 0.26, y + 0.01, label, va="center", fontsize=FS - 1.8, color=SUB)
        x += 0.26 + 0.075 * len(label) + 0.25


# ------------------------------------------------------------------------------------------------ panel: the model
def draw_model(C, S, y0, header=None):
    """Model panel with its bottom at y0 (height 2.55)."""
    if header:
        C.text(0.05, y0 + 2.5, header, va="center", fontsize=FS - 0.5, weight="bold")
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
    C.text(0.05, top + 0.12, "4 cameras × 4 frames", va="center", fontsize=FS - 1.5, color=SUB)
    gw = 2 * tw + gap
    yh, yc_cmd, bh_in = y0 + 0.6, y0 + 0.2, 0.34
    box2(C, 0.05, yh, gw, bh_in, "ego history: 16 poses, 1.5 s", kind="input", fs_title=FS - 1.6)
    box2(C, 0.05, yc_cmd, gw, bh_in, f"command: “{S['meta']['nav_text']}”", kind="input", fs_title=FS - 1.6)

    yc = top - th - gap / 2                      # centre line of the model row
    box2(C, 2.38, yc, 0.8, 0.72, "ViT", "vision\nencoder", kind="frozen")
    arrow2(C, (0.05 + gw + 0.04, yc), (2.38, yc))
    lx, lw_, lb, lt = 3.62, 1.35, y0 + 0.03, yc + 0.5
    box2(C, lx, (lb + lt) / 2, lw_, lt - lb, "language model", "Cosmos-Reason2-8B\n4-bit weights", kind="frozen")
    arrow2(C, (3.18, yc), (lx, yc), "tokens")
    arrow2(C, (0.05 + gw, yh), (lx, yh))
    arrow2(C, (0.05 + gw, yc_cmd), (lx, yc_cmd))
    cot = S["cots"][MODELS[0][0]]
    assert all(c == cot for c in S["cots"].values()) and len(cot) == 1, S["cots"]
    w = cot[0].split()
    C.text(lx + lw_ / 2, lt + 0.06, "writes: “" + " ".join(w[:4]) + "\n" + " ".join(w[4:]) + "”", ha="center", va="bottom",
           fontsize=FS - 1.8, style="italic", color=SUB, linespacing=1.15)
    ex = 5.55
    box2(C, ex, yc, 1.3, 0.72, "action expert", "flow matching,\n8 Euler steps", kind="tuned")
    arrow2(C, (lx + lw_, yc), (ex, yc), "KV cache")
    ux = 7.4
    box2(C, ux, yc, 0.9, 0.72, "unicycle", "integration", kind="ctrl")
    arrow2(C, (ex + 1.3, yc), (ux, yc))
    C.text((ex + 1.3 + ux) / 2, yc - 0.06, "64 ×\n(a, κ)", ha="center", va="top", fontsize=FS - 1.8, color=SUB, linespacing=1.15)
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
    C.text(8.53, yc + ih / 2 + 0.05, "64 waypoints, 0.1 s apart", va="bottom", fontsize=FS - 1.5, weight="bold")
    C.text(8.53, yc - ih / 2 - 0.05, f"plan 16 of 16, L = {La:.1f} m", va="top", fontsize=FS - 2, color=SUB)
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
    """Controller panel with its bottom at y0 (height 3.0)."""
    o, p, v = E["replay"], E["plan"], E["speed_mps"]
    color = MODELS[0][2]
    fv = FS - 2
    if header:
        C.text(0.05, y0 + 2.95, header, va="center", fontsize=FS - 0.5, weight="bold")
    C.text(0.05, y0 + 2.7, "64 waypoints, 0.1 s apart", va="center", fontsize=FS - 1.5, weight="bold")
    C.text(0.05, y0 + 2.53, f"{MODELS[0][1]}, route {E['route']}, {3.6 * v:.1f} km/h", va="center", fontsize=fv, color=SUB)
    ax = C.inset(0.45, y0 + 0.38, 1.35, 2.02)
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
    ax.text(-0.15, 3.65, "α", fontsize=FS - 1, ha="right", va="bottom")
    ax.text(-ty + 0.4, tx, f"$k$ = {k + 1}", fontsize=fv, ha="left", va="center")
    ax.set_xlim(-3.2, 3.2)
    ax.set_ylim(-1.5, 8.5)
    ax.set_aspect("equal")
    ax.set_xticks([-3, 0, 3])
    ax.set_xticklabels(["3", "0", "3"])
    ax.set_yticks([0, 4, 8])
    ax.set_xlabel("left | right (m)", fontsize=FS - 1.5, labelpad=1)
    ax.set_ylabel("forward (m)", fontsize=FS - 1.5, labelpad=1)
    ax.tick_params(labelsize=FS - 2)

    ym, pw = y0 + 1.47, 1.3
    arrow2(C, (1.88, ym), (2.08, ym))
    box2(C, 2.08, ym, pw, 1.0, "path length", "$s_k$ up to waypoint $k$\n$t_k$ = 0.1$k$ s,  $L$ = $s_{64}$", kind="ctrl")
    C.text(2.08 + pw / 2, ym - 0.56, f"$L$ = {o['L']:.1f} m", ha="center", va="top", fontsize=fv, color=color)
    rows = {
        y0 + 2.22: [("target point", "first $k$ with $s_k$ ≥ $l$\n$l$ = 5 + 0.4$v$\n(turns: 5.5 + 0.3$v$)",
                    f"$l$ = {o['lookahead_m']:.1f} m → $k$ = {k + 1} ({(k + 1) * 0.1:.1f} s)"),
                   ("heading error α", "angle from the car's\nheading to the target",
                    f"α = {np.degrees(o['alpha_rad']):.1f}° (to the right)"),
                   ("steering PID", "$s$ = 1.95α + 0.05ΣαΔ$t$ + 0.2Δα/Δ$t$\n|Δ$s$| ≤ 0.1 per step, |$s$| ≤ 0.8",
                    f"$s$ = {o['steer_pid']:.2f} → {o['steer_limited']:.2f} (limits)")],
        y0 + 0.72: [("planned speed", "$v_p$ = $s_k$ / $t_k$\nat the target point",
                    f"$v_p$ = {o['v_planned_kmh']:.1f} km/h"),
                   ("target speed $v^*$", "≤ √(2·1.8·$L$), curve limit,\n35 km/h; 0 if the\nstandstill gate holds",
                    f"$v^*$ = {o['target_speed_kmh']:.1f} km/h (car {3.6 * v:.1f})"),
                   ("speed PID", "$u$ = 1.0$e$ + 0.05Σ$e$Δ$t$,  $e$ = $v^*$ − $v$\nthrottle ≤ 0.6, or brake",
                    f"$e$ = {o['speed_error_kmh']:.1f} → $u$ = {o['u']:.1f} → throttle {o['throttle_pid']:.1f}")],
    }
    x0, gap, bws, bh = 3.68, 0.17, (1.6, 1.75, 2.0), 0.82
    for yc, boxes in rows.items():
        arrow2(C, (2.08 + pw, ym + (0.25 if yc > ym else -0.25)), (x0, yc))
        x = x0
        for k_, ((title, rule, val), bw) in enumerate(zip(boxes, bws)):
            box2(C, x, yc, bw, bh, title, rule, kind="ctrl", fs_sub=FS - 2.2)
            C.text(x + bw / 2, yc - bh / 2 - 0.05, val, ha="center", va="top", fontsize=fv, color=color)
            if k_ < len(boxes) - 1:
                arrow2(C, (x + bw, yc), (x + bw + gap, yc))
            x += bw + gap
        xe = x - gap
    xs, sw = xe + 0.25, 10.42 - xe - 0.25
    box2(C, xs, ym, sw, 1.0, "output", "smoothed,\nto CARLA", kind="out")
    for yc in rows:
        arrow2(C, (xe, yc), (xs, ym + (0.25 if yc > ym else -0.25)))
    L = E["logged"]
    C.text(xs + sw / 2, ym - 0.56, f"steer {o['steer']:.2f}\nthrottle {o['throttle']:.2f}\nlogged:\n{L['steer']:.2f}, {L['throttle']:.2f}",
           ha="center", va="top", fontsize=fv, color=color, linespacing=1.15)


def controller_values(E):
    o = E["replay"]
    return {"rule": " ".join(example_step.__doc__.split("The worked example: ")[1].split()), "route": E["route"],
            "step": E["step"], "speed_mps": E["speed_mps"], "logged": E["logged"],
            "replay": {k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in o.items()}}


# ------------------------------------------------------------------------------------------------ figures
def fig_merged(S, E=None):
    E = E or example_step()
    C = Canvas(10.45, 5.78)
    model = draw_model(C, S, 3.1, header=f"(a) The model at one control step (replay state {STATE})")
    C.ax.plot([0.05, 10.4], [3.06, 3.06], color="#C8C8C8", lw=0.8)
    draw_controller(C, E, 0.0, header="(b) The controller at every step (20 Hz), on one logged step")
    problems = C.check("figure 1")
    C.fig.savefig(OUT / "figure_1.png", dpi=300, metadata={"Software": None})
    plt.close(C.fig)
    return {"model": model, "controller": controller_values(E), "layout_problems": problems}


# ------------------------------------------------------------------------------------------------ figure: closed loop
def gate_events(tag, min_hold=20, v_drive=2.0, before=100, after=400):
    """Closed-loop runs of one checkpoint (first default pass), routes in ascending order. A stop-and-start event: the
    gate holds for at least `min_hold` consecutive steps (1 s at 20 Hz) right after driving above `v_drive` m/s (within
    `before` steps), and the car drives above `v_drive` again within `after` steps of the release."""
    dirs = sorted(CLOSED_LOOP.glob(f"{tag}_[0-9]*"), key=lambda p: int(p.name.rsplit("_", 1)[1]))
    assert len(dirs) == 44, (tag, len(dirs))
    events, holds, longest = [], 0, 0
    for d in dirs:
        rows = [json.loads(line) for line in open(d / "predicted_trajectories.jsonl")]
        rows = [r for r in rows if r.get("pred_waypoints") is not None and len(r["pred_waypoints"]) >= 5]
        sp = np.array([r["speed"] for r in rows])
        g = np.array([controller_targets(r["pred_waypoints"], r["speed"])["gate"] for r in rows])
        k = 0
        while k < len(g):
            if not g[k]:
                k += 1
                continue
            j = k
            while j < len(g) and g[j]:
                j += 1
            holds += 1
            longest = max(longest, j - k)
            if j - k >= min_hold and k > 0 and sp[max(0, k - before):k].max() > v_drive and j < len(sp) \
                    and sp[j:j + after].max() > v_drive:
                events.append({"route": int(d.name.rsplit("_", 1)[1]), "step": int(rows[k]["step"]), "hold_steps": j - k})
            k = j
    return events, holds, longest


def fig_closed_loop(S):
    stats = {}
    for m, n, c in MODELS:
        tag = {"Balanced-6400": "model_matrix_golden_6400_full", "Hazard-heavy-6400": "model_matrix_flooded_6400_full"}[n]
        ev, holds, longest = gate_events(tag)
        stats[n] = {"tag": tag, "gate_holds": holds, "longest_hold_steps": longest, "events": ev}
    n, c = MODELS[1][1], MODELS[1][2]
    e = stats[n]["events"][0]                                       # the first event by route number
    rows = [json.loads(line) for line in open(CLOSED_LOOP / f"{stats[n]['tag']}_{e['route']}/predicted_trajectories.jsonl")]
    rows = [r for r in rows if r.get("pred_waypoints") is not None and len(r["pred_waypoints"]) >= 5]
    t = (np.array([r["step"] for r in rows]) - e["step"]) / 20.0
    keep = (t >= -5) & (t <= 15)
    R = [r for r, k in zip(rows, keep) if k]
    t = t[keep]
    res = [controller_targets(r["pred_waypoints"], r["speed"]) for r in R]
    L = np.array([x["L"] for x in res])
    g = np.array([x["gate"] for x in res])
    sp = np.array([r["speed"] for r in R])
    thr = np.array([r["throttle"] for r in R])
    brk = np.array([r["brake"] for r in R])

    fig, axes = plt.subplots(3, 1, figsize=(10.45, 3.9), sharex=True, gridspec_kw={"hspace": 0.18})
    for ax in axes:
        for tt in t[g]:
            ax.axvspan(tt - 0.025, tt + 0.025, color="0.86", lw=0, zorder=0)
    top = 15.0
    axes[0].plot(t[L <= top], L[L <= top], "o", ms=1.8, color=c)
    axes[0].plot(t[L > top], np.full((L > top).sum(), top - 0.35), "^", ms=2.4, color=c, mew=0)
    axes[0].axhline(1.5, color="black", ls="--", lw=0.9)
    axes[0].axhline(2.0, color="black", ls=":", lw=0.9)
    axes[0].set_ylim(0, top)
    axes[0].set_ylabel("plan\nextent L (m)")
    axes[1].plot(t, sp, color="black", lw=1.2)
    axes[1].set_ylabel("speed\n(m/s)")
    axes[1].set_ylim(0, None)
    axes[2].plot(t, thr, color="#009E73", lw=1.2, label="throttle")
    axes[2].plot(t, brk, color="#CC79A7", lw=1.2, label="brake")
    axes[2].set_ylim(0, 1)
    axes[2].set_ylabel("command")
    axes[2].legend(loc="upper right", frameon=False, ncol=2, fontsize=FS - 1)
    axes[2].set_xlabel("time from the first step of the stop (s)")
    axes[2].set_xlim(-5, 15)
    for ax in axes:
        ax.tick_params(labelsize=FS - 1)
    fig.align_ylabels(axes)
    fig.savefig(OUT / "figure_2.png", dpi=300, bbox_inches="tight", metadata={"Software": None})
    plt.close(fig)
    coc = sorted({r.get("coc") for r in R if r.get("coc")})
    return {"rule": "first stop-and-start event of Hazard-heavy-6400 (first default pass) by route number: gate held >= 1 s "
                    "right after driving above 2 m/s, then driving above 2 m/s again within 20 s",
            "event": e, "window_s": [-5, 15], "plans_above_15_m_drawn_at_top": int((L > top).sum()), "gated_steps_in_window": int(g.sum()), "steps_in_window": int(len(g)),
            "reasoning_in_window": coc[:5], "per_checkpoint": {k: {kk: (vv if kk != "events" else len(vv)) for kk, vv in s.items()}
                                                               for k, s in stats.items()}}


def main():
    S = load_state()
    E = example_step()
    out = {"state": STATE, "clip_id": S["meta"]["clip_id"], "scenario": S["meta"]["scenario"], "speed_mps": S["speed"],
           "nav_text": S["meta"]["nav_text"], "reasoning": S["cots"], "tokens": S["tokens"], "vehicle": S["vehicle"],
           "camera": S["camera"], "history_max_abs_xy_m": float(np.abs(S["history"][:, :2]).max()),
           "figure_1": fig_merged(S, E), "figure_2": fig_closed_loop(S)}
    VALUES.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float) + "\n")
    for k in ("figure_1", "figure_2"):
        print(k, "layout problems:", out[k].get("layout_problems", "n/a"))


if __name__ == "__main__":
    main()
