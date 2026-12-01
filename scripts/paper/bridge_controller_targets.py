"""Deterministic part of the bridge controller, for figures (no CARLA, no PID state).

Mirrors step 6 of AlpamayoBridgeAgent.run_step in
src/lead/evaluation/agents/alpamayo/alpamayo_bridge_agent.py (the default controller, left unchanged):
lookahead distance, target waypoint, target speed, standstill gate and starting torque, computed from one plan
and the current speed. The PID outputs (steer, throttle, brake) are not reproduced: they depend on the controller's
state from earlier steps. scripts/paper/check_bridge_controller_port.py runs the original lines of the bridge on
logged plans and requires the same results as this port.

Frames: the plan is given as the model returns it (ego frame, x forward, y left, metres). The bridge flips y to
CARLA's frame and moves the points into the world frame; neither changes path lengths or the turn angles below
(the angles use |y|), so the port works in the model frame.
"""
import math

import numpy as np

DT = 0.1                      # waypoint spacing of the plan (s)
GATE_L = 1.5                  # gate, first clause: L < 1.5 m
GATE_SLOW_V, GATE_SLOW_L = 0.5, 2.0   # gate, second clause: v < 0.5 m/s and L < 2.0 m
V_MAX_KMH = 35.0
A_LIMIT = 1.8                 # m/s^2 in the kinematic extent limit sqrt(2 a L)


def controller_targets(plan_xyz, speed_mps):
    """plan_xyz: (K, 2 or 3) waypoints in the model frame; speed_mps: current speed. Returns a dict."""
    wp = np.asarray(plan_xyz, dtype=np.float64)
    v = float(speed_mps)
    seg = np.linalg.norm(np.diff(wp[:, :2], axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    L = float(cum[-1])

    max_turn = 0.0
    if len(wp) >= 15:
        angles = [math.atan2(abs(p[1]), max(p[0], 1.0)) for p in wp[5:min(35, len(wp))]]
        max_turn = max(angles) if angles else 0.0
    turning = max_turn > 0.087
    lookahead = float(np.clip(5.5 + 0.3 * v, 5.0, 8.5)) if turning else float(np.clip(5.0 + 0.4 * v, 5.0, 12.0))
    idx = int(min(np.searchsorted(cum, lookahead), len(wp) - 1))

    v_planned = (float(cum[idx]) / ((idx + 1) * DT)) * 3.6
    i_down = min(24, len(wp) - 1)
    v_down = (float(cum[i_down]) / ((i_down + 1) * DT)) * 3.6
    base = 0.6 * v_down + 0.4 * v_planned if v_down < v_planned else v_planned
    v_extent = math.sqrt(max(0.0, 2.0 * A_LIMIT * L)) * 3.6
    target = float(np.clip(min(base, v_extent), 0.0, V_MAX_KMH))
    curve_limit = None
    if max_turn > 0.06:
        curve_limit = max(10.0, V_MAX_KMH - max_turn * 100.0)
        target = min(target, curve_limit)

    target_before_gate = target
    gate = (L < GATE_L) or (v < GATE_SLOW_V and L < GATE_SLOW_L)
    if gate:
        target = 0.0
    start_push = (not gate) and v < 1.5 and target > 4.0 and L >= 2.5
    holding_brake = (0.45 if v < 0.3 else min(1.0, 0.45 + 0.15 * v)) if gate else None
    return {"L": L, "max_turn_rad": max_turn, "turning": turning, "lookahead_m": lookahead, "target_idx": idx,
            "target_xy": (float(wp[idx, 0]), float(wp[idx, 1])), "v_planned_kmh": v_planned, "v_downstream_kmh": v_down,
            "v_extent_limit_kmh": v_extent, "curve_limit_kmh": curve_limit, "target_speed_before_gate_kmh": target_before_gate, "target_speed_kmh": target, "gate": gate,
            "start_push": start_push, "holding_brake": holding_brake}


# CARLA's VehiclePIDController as the bridge sets it up (3rd_party/CARLA/fail2drive_0915/PythonAPI/carla/agents/navigation/
# controller.py; gains, dt and limits from alpamayo_bridge_agent.py), and the bridge's overrides and smoothing.
LAT = {"K_P": 1.95, "K_I": 0.05, "K_D": 0.2}
LON = {"K_P": 1.0, "K_I": 0.05, "K_D": 0.0}
PID_DT, PID_BUFFER = 0.05, 10
MAX_THROTTLE, MAX_BRAKE, MAX_STEER, MAX_STEER_CHANGE = 0.6, 1.0, 0.8, 0.1
SMOOTH_STEER, SMOOTH_STEER_TURNING, SMOOTH_PEDAL = 0.60, 0.85, 0.25


def replay_commands(steps):
    """Run the whole control chain over consecutive logged steps of one route.

    steps: iterable of (plan_xyz in the model frame, speed in m/s), in order, one per step on which the bridge ran its
    controller (the steps with a plan; steps without one leave the controller state unchanged). Returns one dict per
    step with the intermediate values and the final steer, throttle and brake. Two simplifications: the speed PID uses
    the logged speedometer speed, while CARLA's uses the norm of the vehicle velocity; the heading error is taken in
    the vehicle's horizontal plane."""
    from collections import deque
    lat, lon = deque(maxlen=PID_BUFFER), deque(maxlen=PID_BUFFER)
    past_steer, prev = 0.0, (0.0, 0.0, 0.0)
    out = []
    for plan, speed in steps:
        c = controller_targets(plan, speed)
        err = c["target_speed_kmh"] - 3.6 * float(speed)
        lon.append(err)
        de, ie = ((lon[-1] - lon[-2]) / PID_DT, sum(lon) * PID_DT) if len(lon) >= 2 else (0.0, 0.0)
        u = float(np.clip(LON["K_P"] * err + LON["K_D"] * de + LON["K_I"] * ie, -1.0, 1.0))
        thr, brk = (min(u, MAX_THROTTLE), 0.0) if u >= 0.0 else (0.0, min(abs(u), MAX_BRAKE))
        x, y_left = c["target_xy"]
        alpha = math.atan2(-y_left, x) if (x or y_left) else 0.0       # positive when the target is to the right
        lat.append(alpha)
        de, ie = ((lat[-1] - lat[-2]) / PID_DT, sum(lat) * PID_DT) if len(lat) >= 2 else (0.0, 0.0)
        s_pid = float(np.clip(LAT["K_P"] * alpha + LAT["K_D"] * de + LAT["K_I"] * ie, -1.0, 1.0))
        s = min(max(s_pid, past_steer - MAX_STEER_CHANGE), past_steer + MAX_STEER_CHANGE)
        s = min(MAX_STEER, s) if s >= 0 else max(-MAX_STEER, s)
        past_steer = s
        thr_pid, brk_pid = thr, brk
        if c["gate"]:
            thr, brk = 0.0, c["holding_brake"]
        elif c["start_push"]:
            thr, brk = max(thr, 0.35), 0.0
        a_s = SMOOTH_STEER_TURNING if c["turning"] else SMOOTH_STEER
        steer = (1 - a_s) * prev[0] + a_s * s
        throttle = (1 - SMOOTH_PEDAL) * prev[1] + SMOOTH_PEDAL * thr
        brake = (1 - SMOOTH_PEDAL) * prev[2] + SMOOTH_PEDAL * brk
        if throttle >= brake:
            brake = 0.0
        else:
            throttle = 0.0
        prev = (steer, throttle, brake)
        out.append({**c, "speed_error_kmh": err, "u": u, "throttle_pid": thr_pid, "brake_pid": brk_pid, "alpha_rad": alpha,
                    "steer_pid": s_pid, "steer_limited": s, "steer": float(np.clip(steer, -1, 1)),
                    "throttle": float(np.clip(throttle, 0, 1)), "brake": float(np.clip(brake, 0, 1))})
    return out
