#!/usr/bin/env python3
"""Camera input at evaluation against the recording rig of the training data (for the limitations of the paper).

Reads the camera mounts of the evaluation agent (AlpamayoBridgeAgent.sensors in
src/lead/evaluation/agents/alpamayo/alpamayo_bridge_agent.py, unchanged file) and of the rig that recorded the
fine-tuning data (lead2alpa lead_integration/scripts/alpamayo/alpamayo_rig.py), and the spacing of the four frames per
camera that the model receives in each case: in closed loop the agent appends the current frame at every 20 Hz
simulator step (no sensor_tick is set, so the cameras render every step); the dataset loader of the training data and
of the replay takes frames 0.1 s apart (load_physical_aiavdataset, time_step = 0.1).
Output: docs/provenance/camera_setup_record.json
"""
import ast
import importlib.util
import inspect
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "src/lead/evaluation/agents/alpamayo/alpamayo_bridge_agent.py"
RIG = Path("/home/aimslab/lead2alpa/lead_integration/scripts/alpamayo/alpamayo_rig.py")
LOADER = Path("/home/aimslab/alpamayo-autoware-alpamayo1.5/src/alpamayo1_5/load_physical_aiavdataset.py")
OUT = ROOT / "docs/provenance/camera_setup_record.json"


def bridge_cameras():
    tree = ast.parse(BRIDGE.read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "sensors")
    ret = next(n for n in ast.walk(fn) if isinstance(n, ast.Return))
    sensors = ast.literal_eval(ret.value)
    return {s["id"]: {k: s[k] for k in ("x", "y", "z", "yaw", "fov", "width", "height")} | {"sensor_tick_set": "sensor_tick" in s}
            for s in sensors if s["type"] == "sensor.camera.rgb"}


def main():
    spec = importlib.util.spec_from_file_location("rig", RIG)
    rig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rig)
    rec = {name: {"x": p[0], "y": p[1], "z": p[2], "yaw": r[2], "fov": f} for name, (_, p, r, f) in rig.ALPAMAYO_RIG.items()}
    ev = bridge_cameras()
    src = BRIDGE.read_text()
    assert "self.history_frames.append(current_step_cams)" in src and "self.num_cam_frames = 4" in src
    step = re.search(r"time_step: float = ([0-9.]+)", LOADER.read_text())
    out = {"evaluation_cameras": ev, "recording_rig_cameras": rec,
           "evaluation_height_m": sorted({c["z"] for c in ev.values()}),
           "recording_height_m": [min(c["z"] for c in rec.values()), max(c["z"] for c in rec.values())],
           "evaluation_side_yaw_deg": sorted({abs(c["yaw"]) for c in ev.values() if c["yaw"]}),
           "recording_side_yaw_deg": sorted({abs(c["yaw"]) for c in rec.values() if c["yaw"]}),
           "frames_per_camera": 4,
           "closed_loop_frame_spacing_s": 1 / 20, "closed_loop_note": "one frame appended per 20 Hz step; no sensor_tick set",
           "training_and_replay_frame_spacing_s": float(step.group(1))}
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if not k.endswith("_cameras")}, indent=1))


if __name__ == "__main__":
    main()
