#!/usr/bin/env python3
"""Check scripts/paper/bridge_controller_targets.py against the original lines of the bridge controller.

The lines of AlpamayoBridgeAgent.run_step from "# 6. Official CARLA VehiclePIDController" up to
"# Adaptive steering responsiveness" are read from the unchanged bridge file and executed on stored plans, with a
stand-in PID that returns zero commands and records the target speed and target waypoint it is given. The port must
give the same plan extent, target waypoint, target speed (before and after the gate), gate decision, starting torque
and holding brake.

Two runs: (1) with a float64 stand-in for the carla module (identity vehicle pose), where every result must match
exactly; (2) with the real carla module (float32 locations) and a non-identity pose, where results must match within
the stated tolerances; any disagreement is listed, not hidden.

Plans: every logged step of every 11th canonical route of the two main checkpoints and the decoupling checkpoint
(closed loop, outputs/local_evaluation/<tag>_<route>/predicted_trajectories.jsonl, with the logged speed), the
16 sampled plans of each checkpoint on replay states 7 and 120, and (float64 run only) synthetic edge cases.

Usage (the repository's virtual environment has the carla module):
  .venv/bin/python scripts/paper/check_bridge_controller_port.py
Exit status 0 if both runs pass. Writes docs/provenance/bridge_controller_check.json.
"""
import hashlib
import json
import math
import sys
import textwrap
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/paper"))
from bridge_controller_targets import controller_targets  # noqa: E402

BRIDGE = ROOT / "src/lead/evaluation/agents/alpamayo/alpamayo_bridge_agent.py"
BRIDGE_SHA256 = ("082c6ecc", "10d3")      # prefix and suffix recorded for the default controller
START, END = "# 6. Official CARLA VehiclePIDController", "# Adaptive steering responsiveness"
GATE = "# 2. Smooth standstill holding"   # the original lines up to here give the target speed before the gate
TAGS = ["model_matrix_golden_6400_full", "model_matrix_flooded_6400_full", "model_matrix_fgbalanced_6400_full"]
REPLAY = Path("/mnt/disk2/r4_sameinput/qualitative/plans")
REPLAY_SPEED = {7: 0.0, 120: 0.03}       # outputs/same_input/*.jsonl, field speed_mps
RECORD = ROOT / "docs/provenance/bridge_controller_check.json"
TOL = {"L": 1e-3, "target_speed_kmh": 1e-3, "target_xy": 1e-3}


def original_block(end=END):
    src = BRIDGE.read_text().splitlines()
    i = next(k for k, s in enumerate(src) if START in s)
    j = next(k for k, s in enumerate(src) if end in s)
    return compile(textwrap.dedent("\n".join(src[i:j])), f"{BRIDGE.name}:{i + 1}-{j}", "exec")


class F64Location:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)


class F64Transform:
    def __init__(self, location=None, rotation=None):
        self.location = location or F64Location()

    def transform(self, loc):          # identity pose
        return F64Location(loc.x, loc.y, loc.z)


f64_carla = types.SimpleNamespace(Location=F64Location, Transform=F64Transform, Rotation=lambda *a, **k: None)


class Waypoint:
    def __init__(self, transform):
        self.transform = transform


class StandInPID:
    def run_step(self, target_speed, waypoint):
        self.target_speed, self.waypoint = target_speed, waypoint
        return types.SimpleNamespace(steer=0.0, throttle=0.0, brake=0.0)


def run_original(code, carla_mod, pose, plan, speed, code_pre_gate=None):
    pid = StandInPID()
    ns = {"np": np, "math": math, "carla": carla_mod, "RawTargetWaypoint": Waypoint, "pred_waypoints": plan,
          "current_speed": float(speed), "current_transform": pose, "self": types.SimpleNamespace(pid_controller=pid)}
    pre = None
    if code_pre_gate is not None:
        ns_pre = dict(ns)
        exec(code_pre_gate, ns_pre)
        pre = ns_pre["target_speed_kmh"]
    exec(code, ns)
    loc = pid.waypoint.transform.location
    return {"L": ns["traj_extent"], "target_idx": ns["target_idx"], "target_world": (loc.x, loc.y, loc.z),
            "target_speed_kmh": ns["target_speed_kmh"], "pid_target_speed": pid.target_speed, "target_before_gate": pre,
            "gate": bool(ns["is_standstill_intended"]), "start_push": (not ns["is_standstill_intended"]) and ns["raw_throttle"] == 0.35,
            "holding_brake": ns["raw_brake"] if ns["is_standstill_intended"] else None}


def plans(synthetic):
    for tag in TAGS:
        dirs = sorted((ROOT / "outputs/local_evaluation").glob(f"{tag}_[0-9]*"), key=lambda p: int(p.name.rsplit("_", 1)[1]))
        for d in dirs[::11]:
            for line in open(d / "predicted_trajectories.jsonl"):
                r = json.loads(line)
                if r.get("pred_waypoints") is not None and len(r["pred_waypoints"]) >= 5:
                    yield f"{d.name}:{r['step']}", np.asarray(r["pred_waypoints"], float), float(r["speed"])
    for f in sorted(REPLAY.glob("*_state*.npz")):
        st = int(f.stem.rsplit("state", 1)[1])
        for k, p in enumerate(np.load(f)["pred_xyz"]):
            yield f"{f.stem}:{k}", p, REPLAY_SPEED[st]
    if synthetic:
        yield from synthetic_plans()


def synthetic_plans():
    """Edge cases the logged plans do not reach: extents at and around every threshold, speeds up to 20 m/s
    (lookahead caps), decelerating plans (downstream blend) and arcs of both signs (turn detection, curve limit)."""
    K = 64
    extents = sorted(set(np.round(np.arange(0.0, 30.01, 0.25), 6)) | {0.64, 1.499, 1.501, 1.55, 1.999, 2.001, 2.499, 2.501})
    speeds = [0.0, 0.29, 0.31, 0.49, 0.51, 1.0, 1.49, 1.51, 3.0, 8.0, 15.0, 17.6, 20.0]
    u = np.arange(1, K + 1) / K
    profiles = {"uniform": u, "decelerating": 1.0 - (1.0 - u) ** 3,     # fraction of the extent covered by waypoint k
                "front-loaded": np.minimum(1.0, u / 0.15)}             # all of it in the first second (extent limit binds)
    for L in extents:
        for pname, frac in profiles.items():
            s = L * frac
            for kappa in (0.0, 0.01, -0.03, 0.08, -0.15):
                if kappa == 0.0:
                    xy = np.stack([s, np.zeros(K)], 1)
                else:
                    xy = np.stack([np.sin(kappa * s) / kappa, (1.0 - np.cos(kappa * s)) / kappa], 1)
                plan = np.concatenate([xy, np.zeros((K, 1))], 1)
                for v in speeds:
                    yield f"synthetic:L={L}:{pname}:kappa={kappa}:v={v}", plan, v


def compare(o, p, world_of, exact):
    bad = []
    tol = (lambda key: 0.0) if exact else (lambda key: TOL[key])
    if abs(o["L"] - p["L"]) > tol("L"):
        bad.append(f"L {o['L']} vs {p['L']}")
    for key in ("target_idx", "gate", "start_push"):
        if o[key] != p[key]:
            bad.append(f"{key} {o[key]} vs {p[key]}")
    if abs(o["target_speed_kmh"] - p["target_speed_kmh"]) > tol("target_speed_kmh") or o["pid_target_speed"] != o["target_speed_kmh"]:
        bad.append(f"target speed {o['target_speed_kmh']} vs {p['target_speed_kmh']}")
    if abs(o["target_before_gate"] - p["target_speed_before_gate_kmh"]) > tol("target_speed_kmh"):
        bad.append(f"target speed before the gate {o['target_before_gate']} vs {p['target_speed_before_gate_kmh']}")
    if (o["holding_brake"] is None) != (p["holding_brake"] is None) or (o["holding_brake"] is not None and abs(o["holding_brake"] - p["holding_brake"]) > 1e-12):
        bad.append(f"holding brake {o['holding_brake']} vs {p['holding_brake']}")
    w = world_of(p["target_xy"], o["target_world"][2])
    if max(abs(a - b) for a, b in zip(w, o["target_world"][:2])) > tol("target_xy"):
        bad.append(f"target point {o['target_world'][:2]} vs {w}")
    return bad


def main():
    sha = hashlib.sha256(BRIDGE.read_bytes()).hexdigest()
    print(f"bridge {BRIDGE.relative_to(ROOT)} sha256 {sha[:8]}...{sha[-4:]}")
    if not (sha.startswith(BRIDGE_SHA256[0]) and sha.endswith(BRIDGE_SHA256[1])):
        print("FAIL: the bridge file is not the recorded default controller")
        return 1
    code, code_pre_gate = original_block(), original_block(GATE)
    import carla
    yaw = math.radians(37.0)
    pose = carla.Transform(carla.Location(x=152.3, y=-48.7, z=0.4), carla.Rotation(yaw=37.0))

    def world_real(xy, _z):     # model frame (y left) -> CARLA local (y right) -> world, as the bridge does
        x, y = xy[0], -xy[1]
        return (152.3 + x * math.cos(yaw) - y * math.sin(yaw), -48.7 + x * math.sin(yaw) + y * math.cos(yaw))

    # The synthetic plans put waypoints exactly on the lookahead distance, where float32 rounding can move the target by
    # one waypoint; they run in the exact float64 run only.
    runs = [("float64 stand-in, identity pose, logged and synthetic plans", f64_carla, F64Transform(), lambda xy, _z: (xy[0], -xy[1]), True, True),
            ("real carla module, non-identity pose, logged plans", carla, pose, world_real, False, False)]
    ok, record = True, {"bridge_sha256": sha, "port_runs": []}
    for name, mod, pose_, world_of, exact, synthetic in runs:
        n, bad, n_gate, n_push = 0, [], 0, 0
        for key, plan, speed in plans(synthetic):
            o, p = run_original(code, mod, pose_, plan, speed, code_pre_gate), controller_targets(plan, speed)
            n += 1
            n_gate += p["gate"]
            n_push += p["start_push"]
            b = compare(o, p, world_of, exact)
            if b:
                bad.append((key, b))
        print(f"{name}: {n} plans ({n_gate} gated, {n_push} with starting torque), {len(bad)} disagreements")
        record["port_runs"].append({"run": name, "plans": n, "gated": n_gate, "starting_torque": n_push, "disagreements": len(bad)})
        for key, b in bad[:20]:
            print("   ", key, "; ".join(b))
        ok &= not bad
    record["replay_vs_logged"] = replay_agreement()
    record["verdict"] = "PASS" if ok else "FAIL"
    RECORD.write_text(json.dumps(record, indent=1) + "\n")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def replay_agreement(tol=0.01):
    """Informational: the whole control chain (replay_commands) against the logged steer, throttle and brake, on every
    step of the first default pass of the two main checkpoints. Not part of PASS/FAIL: the speed PID in CARLA reads the
    norm of the vehicle velocity, the replay the logged speedometer speed."""
    from bridge_controller_targets import replay_commands
    result = {}
    for tag in ("model_matrix_golden_6400_full", "model_matrix_flooded_6400_full"):
        errs, speeds = [], []
        for d in sorted((ROOT / "outputs/local_evaluation").glob(f"{tag}_[0-9]*")):
            rows = [json.loads(line) for line in open(d / "predicted_trajectories.jsonl")]
            rows = [r for r in rows if r.get("pred_waypoints") is not None and len(r["pred_waypoints"]) >= 5]
            rep = replay_commands((np.asarray(r["pred_waypoints"], float), float(r["speed"])) for r in rows)
            errs.append(np.abs(np.array([(o["steer"], o["throttle"], o["brake"]) for o in rep])
                               - np.array([(r["steer"], r["throttle"], r["brake"]) for r in rows])))
            speeds.append(np.array([float(r["speed"]) for r in rows]))
        e, sp = np.concatenate(errs), np.concatenate(speeds)
        miss = e >= tol
        at_rest = {ch: int((miss[:, k] & (sp < 0.1)).sum()) for k, ch in enumerate(("steer", "throttle", "brake"))}
        n_miss = {ch: int(miss[:, k].sum()) for k, ch in enumerate(("steer", "throttle", "brake"))}
        within = (e < tol).mean(0) * 100
        print(f"replay vs logged commands, {tag}: {len(e)} steps; within {tol} steer {within[0]:.1f} %, throttle {within[1]:.1f} %, "
              f"brake {within[2]:.1f} %, all three {(e < tol).all(1).mean() * 100:.1f} %; median abs diff {np.median(e, 0).round(4).tolist()}")
        result[tag] = {"steps": int(len(e)), "tolerance": tol, "within_pct": {"steer": float(within[0]), "throttle": float(within[1]),
                       "brake": float(within[2]), "all_three": float((e < tol).all(1).mean() * 100)},
                       "median_abs_diff": [float(x) for x in np.median(e, 0)],
                       "steps_outside_tolerance": n_miss, "of_which_below_0.1_mps": at_rest}
    return result


if __name__ == "__main__":
    sys.exit(main())
