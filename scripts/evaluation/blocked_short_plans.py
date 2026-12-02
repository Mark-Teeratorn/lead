#!/usr/bin/env python3
"""Blocked steps whose logged plan is shorter than 2.0 m (post hoc, descriptive; Supplementary Section S4.5).

At rest the standstill gate fires for L < 2.0 m and sets the throttle to 0, yet a small share of blocked steps
(throttle >= 0.35, no brake, speed < 0.1 m/s, in a run of >= 100 steps) carry a logged plan under 2.0 m. This counts
them and how many are single short plans between two long ones, with the logged throttle at those steps.
Definitions of blocked_masks in paper_reanalysis.py, unchanged.

Usage: .venv/bin/python scripts/evaluation/blocked_short_plans.py
Output: docs/provenance/blocked_short_plans.json
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import fullload_analysis as fa  # noqa: E402
import paper_reanalysis as pr  # noqa: E402

TAGS = {'Balanced-6400 first pass': 'model_matrix_golden_6400_full', 'Balanced-6400 second pass': 'model_matrix_golden_6400_run2_full'}
OUT = pr.ROOT / 'docs/provenance/blocked_short_plans.json'


def main():
    res = {'label': 'post hoc, descriptive; blocked steps with a logged plan under 2.0 m', 'tags': TAGS}
    for name, tag in TAGS.items():
        arm, _ = fa.load_arm(tag)
        assert len(arm) == 44, name
        n_blocked = n_short = n_single = 0
        thr = []
        for r in pr.CANONICAL_44:
            rd = arm[r]
            L, throttle = np.asarray(rd['L']), np.asarray(rd['throttle'])
            idx = np.where(pr.blocked_masks(rd)[0])[0]
            n_blocked += len(idx)
            short = idx[L[idx] < 2.0]
            n_short += len(short)
            n_single += sum(1 for t in short if (t == 0 or L[t - 1] >= 2.0) and (t + 1 >= len(L) or L[t + 1] >= 2.0))
            thr += throttle[short].tolist()
        res[name] = {'blocked_steps': n_blocked, 'short_plan_steps': n_short,
                     'short_plan_share_pct': 100.0 * n_short / n_blocked if n_blocked else None,
                     'single_short_plan_between_long_ones': n_single,
                     'min_logged_throttle_at_short_plan_steps': float(min(thr)) if thr else None}
    OUT.write_text(json.dumps(res, indent=1) + '\n')
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
