#!/usr/bin/env python3
"""Generate revision figures (PNG, 300 dpi) into docs/figures/revision/, in the shared style of scripts/paper/figure_style.py.
Figure 1 (pipeline) comes from make_pipeline_figures.py, Figure 2 from make_qualitative_figure.py. Fonts are sized so
that every figure prints its text at the same size in the IEEE Access PDF (figure_style.size_for).

Second series (checkpoints loaded in full; main text):
figure_3.png   fig_full_extent_cdf: empirical CDFs of the predicted extent L (Balanced-6400 = golden_6400, Hazard-heavy-6400 = flooded_6400, Decoupling-6400, Base-Rerun)
figure_4.png   fig_full_paired_plans: per-route share of near-stationary plans, mean of the two passes (dumbbell)
figure_5.png   fig_full_by_controller: checkpoint x controller standstill, split into blocked time and the rest
First series (partly loaded models; supplement):
figure_S1.png  fig_paired_standstill: per-route standstill dumbbell (Golden-6400 vs Flooded-6400-Matched)
figure_S2.png  fig_extent_cdf: empirical CDFs of predicted trajectory extent L
figure_S3.png  fig_model_by_controller: model x controller standstill, split into blocked time and the rest
figure_S4.png  fig_low_speed_plans: plans at 0.5 m/s or less (analysis V of the manifest)

Usage: make_figures.py [--series first|second|all]   (default all)
"""
import json
import sys
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker  # noqa: E402
import matplotlib.colors  # noqa: E402

ROOT = Path("/home/aimslab/lead")
OUT = ROOT / "docs/figures/revision"
sys.path.insert(0, str(ROOT / "scripts/evaluation"))
from compute_paper_tables import CANONICAL_44, MODEL_PREFIXES, load_model_data  # noqa: E402

C_GOLD, C_FLOOD = "#0072B2", "#D55E00"
MANIFEST = ROOT / "docs/provenance/paper_reanalysis_manifest.json"
NAME_G, NAME_F = "Golden-6400", "Flooded-6400-Matched"
LABEL = {NAME_G: "Golden-6400", NAME_F: "Flooded-6400"}  # names used in the manuscript
OVERLAP_7 = ["1852", "1825", "2286", "23901", "23695", "3464", "2164"]  # train_eval_overlap_canonical44.json
sys.path.insert(0, str(ROOT / "scripts/paper"))
import figure_style  # noqa: E402
figure_style.apply()


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=300, bbox_inches="tight", metadata={"Software": None})
    plt.close(fig)
    print(f"wrote {OUT / name}")


def fig_paired_standstill(g, f):
    routes = [r for r in CANONICAL_44 if r in g and r in f]
    vg = np.array([g[r]["standstill_fraction"] * 100 for r in routes])
    vf = np.array([f[r]["standstill_fraction"] * 100 for r in routes])
    order = np.argsort(vf - vg, kind="stable")
    routes, vg, vf = [routes[i] for i in order], vg[order], vf[order]
    print(f"fig_paired_standstill: n={len(routes)} mean {NAME_G}={vg.mean():.2f}  mean {NAME_F}={vf.mean():.2f}")
    y = np.arange(len(routes))
    fig, ax = plt.subplots(figsize=(6.5, 9))
    ax.hlines(y, vg, vf, color="0.7", lw=1.5, zorder=1)
    ax.scatter(vg, y, color=C_GOLD, s=28, zorder=2, label=LABEL[NAME_G])
    ax.scatter(vf, y, color=C_FLOOD, s=28, zorder=2, label=LABEL[NAME_F])
    ax.axvline(vg.mean(), color=C_GOLD, ls="--", lw=1.2)
    ax.axvline(vf.mean(), color=C_FLOOD, ls="--", lw=1.2)
    man = json.loads(MANIFEST.read_text())
    overlap = set(man["R"]["overlap_routes_7"]) if "overlap_routes_7" in man.get("R", {}) else set(OVERLAP_7)
    tuning = {str(r) for r in man["H"]["tuning_routes_union"]}
    print(f"fig_paired_standstill: marked {len(overlap & set(routes))} overlap and {len(tuning & set(routes))} tuning routes")
    labels = [r + ("*" if r in overlap else "") + ("\u2020" if r in tuning else "") for r in routes]
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_ylim(-0.8, len(routes) - 0.2)
    ax.set_xlabel("Standstill time (% of route steps)")
    ax.set_ylabel("Route")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False)
    save(fig, "figure_S1.png")


def fig_extent_cdf(g, f):
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    for d, name, c in ((g, NAME_G, C_GOLD), (f, NAME_F, C_FLOOD)):
        L = np.concatenate([np.asarray(d[r]["ltrajs"], float) for r in CANONICAL_44 if r in d])
        L = np.clip(np.sort(L), 0.1, None)
        ax.step(L, np.arange(1, len(L) + 1) / len(L), where="post", color=c, lw=1.8, label=f"{LABEL[name]} (n={len(L):,} steps)")
    for x, lab, ha in ((0.64, "0.64 m", "right"), (1.5, "1.5 m", "right"), (2.0, "2.0 m", "left")):
        ax.axvline(x, color="0.4", ls="--", lw=1)
        ax.text(x, 1.02, lab, ha=ha, va="bottom", fontsize=9, color="0.25",
                transform=ax.get_xaxis_transform())
    ax.set_xscale("log")
    ax.set_xlim(0.1, 100)
    ax.set_ylim(0, 1)
    ax.set_xlabel("Predicted trajectory extent L (m)")
    ax.set_ylabel("Cumulative fraction of steps")
    ax.legend(loc="lower right", frameon=False)
    save(fig, "figure_S2.png")


def route_bootstrap_ci(vals, n=10000, seed=0):
    rng = np.random.default_rng(seed)
    vals = np.asarray(vals, float)
    means = vals[rng.integers(0, len(vals), (n, len(vals)))].mean(axis=1)
    return np.percentile(means, [2.5, 97.5])


def fig_model_by_controller():
    """Standstill by model and controller, split into blocked time (analysis U of the manifest) and the rest."""
    pref = {"Golden": "model_matrix_golden_6400_nogate", "Flooded": "model_matrix_flooded_6400_nogate"}
    nog = {k: load_model_data([p]) for k, p in pref.items()}
    if any(len(v) < len(CANONICAL_44) for v in nog.values()):
        print("fig_model_by_controller skipped: gate-off runs incomplete "
              f"({', '.join(f'{k}: {len(v)}/{len(CANONICAL_44)}' for k, v in nog.items())})")
        return
    dflt = {"Golden": load_model_data(MODEL_PREFIXES["Golden-6400"]),
            "Flooded": load_model_data(MODEL_PREFIXES["Flooded-6400-Matched"])}
    U = json.loads(MANIFEST.read_text())["U"]["routes_with_blocked_time"]
    arm = {("Golden", 0): "Golden-6400 run1", ("Flooded", 0): "Flooded-6400-Matched run1",
           ("Golden", 1): "Golden-6400 nogate", ("Flooded", 1): "Flooded-6400-Matched nogate"}
    fig, ax = plt.subplots(figsize=(6, 4.2))
    x, w = np.arange(2), 0.36
    for j, data in enumerate((dflt, nog)):
        for i, k in enumerate(("Golden", "Flooded")):
            v = [data[k][r]["standstill_fraction"] * 100 for r in CANONICAL_44]
            m, (lo, hi) = np.mean(v), route_bootstrap_ci(v)
            u = U[arm[(k, j)]]
            assert abs(u["mean_standstill_pct"] - m) < 1e-6, "manifest and step logs disagree on mean standstill"
            blk = u["mean_blocked_pct"]
            c, xpos = (C_GOLD, C_FLOOD)[i], x[j] + (i - 0.5) * w
            ax.bar(xpos, m - blk, w, color=c, edgecolor="white", label=LABEL[(NAME_G, NAME_F)[i]] if j == 0 else None)
            ax.bar(xpos, blk, w, bottom=m - blk, color=c, alpha=0.45, hatch="///", edgecolor="white")
            ax.errorbar(xpos, m, yerr=[[m - lo], [hi - m]], color="k", capsize=3, lw=1)
            print(f"fig_model_by_controller: {arm[(k, j)]}: standstill {m:.2f} %, of which blocked {blk:.2f} %")
    ax.bar(0, 0, 0, color="0.6", alpha=0.45, hatch="///", edgecolor="white", label="of which blocked time")
    ax.set_xticks(x)
    ax.set_xticklabels(["Default controller", "Gate-off controller"])
    ax.set_ylabel("Standstill time (% of route steps)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.14), ncol=3, fontsize=9.5,
              columnspacing=1.2, handlelength=1.6)
    save(fig, "figure_S3.png")


def fig_low_speed_plans():
    """Plans at low speed, from analysis V of the manifest (no step logs are read here)."""
    V = json.loads(MANIFEST.read_text())["V"]
    rows = V["golden_minus_flooded"]
    parts = [("low_speed_stays_put", "stays put (L < 0.64 m)", 1.0),
             ("low_speed_in_between", "in between", 0.5),
             ("low_speed_starts_moving", "starts moving (L \u2265 2 m)", 0.2)]
    fig, (a, b) = plt.subplots(1, 2, figsize=(11.5, 4.3), gridspec_kw={"width_ratios": [1.25, 1.25], "wspace": 0.3})
    groups = [("default controller, run1", "Default,\npass 1"), ("default controller, run2", "Default,\npass 2"),
              ("gate-off controller", "Gate-off")]
    groups = [(k, lab) for k, lab in groups if "low_speed_stays_put" in rows.get(k, {})]   # a pass still pending is left out
    x, w = np.arange(len(groups)), 0.36
    for j, (key, _) in enumerate(groups):
        for i, side in enumerate(("mean_first", "mean_second")):  # first = Golden, second = Flooded
            c, xpos, bottom = (C_GOLD, C_FLOOD)[i], x[j] + (i - 0.5) * w, 0.0
            vals = [rows[key][k][side] for k, _, _ in parts]
            assert abs(sum(vals) - 100) < 1e-6, "the three plan classes must add to 100 %"
            for v, (_, _, alpha) in zip(vals, parts):
                a.bar(xpos, v, w, bottom=bottom, color=c, alpha=alpha, edgecolor="white")
                bottom += v
            a.text(xpos, vals[0] + 2.5, f"{vals[0]:.0f} %", ha="center", va="bottom", fontsize=10)
            print(f"fig_low_speed_plans: {key}, {('Golden', 'Flooded')[i]}: "
                  + ", ".join(f"{lab} {v:.2f} %" for v, (_, lab, _) in zip(vals, parts)))
    for i, name in enumerate((NAME_G, NAME_F)):
        a.bar(0, 0, 0, color=(C_GOLD, C_FLOOD)[i], label=LABEL[name])
    a.bar(0, 0, 0, color="none", label=" ")  # filler so that the second legend column holds the three plan classes
    for _, lab, alpha in parts:
        a.bar(0, 0, 0, color="0.25", alpha=alpha, label=lab)
    a.set_xticks(x)
    a.set_xticklabels([lab for _, lab in groups])
    a.set_ylim(0, 100)
    a.set_ylabel("Plans at \u2264 0.5 m/s (% of steps, route mean)")
    a.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.3), ncol=2, fontsize=9, columnspacing=1.0)
    a.set_title("(a)", loc="left", fontsize=11, y=1.3)

    # Panel (b): means of per-route shares (addendum 22a), with the re-evaluated unadapted policy and the decoupling checkpoint.
    man = json.loads(MANIFEST.read_text())
    means = man["review17"]["a_base_reference"]["means_of_per_route_values"]
    train = dict(V["training_set_reference"]["low_speed_stays_put_pct"])
    dec = json.loads((ROOT / "docs/provenance/decoupling_dataset_composition.json").read_text())
    train["floodedgroups_balanced_6400"] = round(dec["sets"]["floodedgroups_balanced_6400"]["low_speed_stays_put_pct"], 1)
    models = [("Base run2", "Base-\nRerun", "0.55", None), ("Flooded-1600", "Flooded-\n1600", C_FLOOD, "flooded_1600"),
              ("Golden-1600", "Golden-\n1600", C_GOLD, "golden_1600"),
              ("Flooded-6400-Hist", "Flooded-\n6400-Hist", C_FLOOD, None),
              ("Flooded-6400-Matched run1", "Flooded-\n6400", C_FLOOD, "flooded_6400"),
              ("Golden-6400 run1", "Golden-\n6400", C_GOLD, "golden_6400"),
              ("Balanced-6400 run1", "Decou-\npling-\n6400", "0.3", "floodedgroups_balanced_6400")]
    for k, (name, lab, c, tkey) in enumerate(models):
        v = means[name]["low_speed_stays_put_pct"]
        b.bar(k, v, 0.62, color=c, edgecolor="white", alpha=0.6 if name == "Flooded-6400-Hist" else 1.0)
        b.text(k, v + 0.8, f"{v:.1f}", ha="center", va="bottom", fontsize=9.5)
        if tkey:
            b.plot([k - 0.36, k + 0.36], [train[tkey]] * 2, color="k", lw=2,
                   label="share in its training set" if tkey == "flooded_1600" else None)
        print(f"fig_low_speed_plans: per-route mean stay-put share {name}: {v:.2f} %"
              + (f" (training set {train[tkey]} %)" if tkey else ""))
    b.set_xticks(range(len(models)))
    b.set_xticklabels([m[1] for m in models], fontsize=8.5)
    b.set_ylim(0, 40)
    b.set_ylabel("Plan stays put at \u2264 0.5 m/s (% of steps, route mean)")
    b.legend(frameon=False, loc="upper right", fontsize=9.5)
    b.set_title("(b)", loc="left", fontsize=11, y=1.3)
    save(fig, "figure_S4.png")


# ---------------------------------------------------------------- second series (checkpoints loaded in full)
FULL_TAGS = {"G1": "model_matrix_golden_6400_full", "G2": "model_matrix_golden_6400_run2_full",
             "F1": "model_matrix_flooded_6400_full", "F2": "model_matrix_flooded_6400_run2_full",
             "D": "model_matrix_fgbalanced_6400_full", "B": "base_run2",
             "GN": "model_matrix_golden_6400_nogate_full", "FN": "model_matrix_flooded_6400_nogate_full"}
C_DEC, C_BASE = "#009E73", "0.35"


def load_full():
    import fullload_analysis as fa
    arms = {}
    for k, tag in FULL_TAGS.items():
        arms[k], skipped = fa.load_arm(tag, require_loading=(k != "B"))
        assert len(arms[k]) == 44, f"{tag}: {len(arms[k])} of 44 routes ({skipped})"
    return arms


def _light_grid(ax, axis="y"):
    ax.grid(axis=axis, color="#E6E6E6", lw=0.6, zorder=0)
    ax.set_axisbelow(True)


def fig_full_extent_cdf(arms):
    figure_style.apply(figure_style.size_for(3))
    sm = figure_style.SMALL * plt.rcParams["font.size"]
    fig, ax = plt.subplots(figsize=(4.2, 3.1))
    _light_grid(ax)
    for keys, name, c, ls in ((("G1", "G2"), "Balanced-6400", C_GOLD, "-"), (("F1", "F2"), "Hazard-heavy-6400", C_FLOOD, "-"),
                              (("D",), "Decoupling-6400", C_DEC, "-"), (("B",), "Base-Rerun", C_BASE, "--")):
        L = np.concatenate([np.asarray(arms[k][r]["L"], float) for k in keys for r in CANONICAL_44])
        print(f"fig_full_extent_cdf: {name}: {len(L)} steps, share L<1.5 m pooled over steps {100 * np.mean(L < 1.5):.2f} %")
        L = np.clip(np.sort(L), 0.1, None)
        ax.step(L, np.arange(1, len(L) + 1) / len(L), where="post", color=c, lw=1.5, ls=ls, label=f"{name} ({len(L):,} steps)", zorder=3)
    for x, lab, ha in ((0.64, "0.64 m", "right"), (1.5, "1.5", "right"), (2.0, "2.0", "left")):
        ax.axvline(x, color="0.55", ls=":", lw=0.9, zorder=2)
        ax.text(x, 1.01, lab, ha=ha, va="bottom", fontsize=sm, color=figure_style.SUB, transform=ax.get_xaxis_transform())
    ax.set_xscale("log")
    ax.set_xlim(0.1, 100)
    ax.set_ylim(0, 1)
    ticks = [0.1, 0.3, 1, 3, 10, 30, 100]
    ax.set_xticks(ticks)
    ax.set_xticklabels(["0.1", "0.3", "1", "3", "10", "30", "100"])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1])
    ax.set_xlabel("plan extent L (m), log scale")
    ax.set_ylabel("share of steps with extent ≤ L")
    leg = ax.legend(loc="upper left", fontsize=sm, frameon=True, framealpha=1, facecolor="white", edgecolor="none",
                    borderpad=0.3, handlelength=1.8)
    leg.set_zorder(4)
    figure_style.title(ax, "Plan extent over all logged steps", "44 routes; the main pair with both passes pooled", pad=13)
    save(fig, "figure_3.png")


def fig_full_paired_plans(arms):
    figure_style.apply(figure_style.size_for(4))
    sm = figure_style.SMALL * plt.rcParams["font.size"]
    import paper_reanalysis as pr
    fn = pr.T_METRICS["plan_rate_L<1.5_pct"]
    routes = list(CANONICAL_44)
    vg = np.mean([[fn(arms[k][r]) for r in routes] for k in ("G1", "G2")], axis=0)
    vf = np.mean([[fn(arms[k][r]) for r in routes] for k in ("F1", "F2")], axis=0)
    ref = json.loads((ROOT / "docs/provenance/fullload_repeat_test_results.json").read_text())
    ref = ref["no decision"]["mean of the two passes, Golden minus Flooded"]["R1 near-stationary plan rate (L < 1.5 m)"]
    assert abs(vg.mean() - ref["mean_first"]) < 1e-9 and abs(vf.mean() - ref["mean_second"]) < 1e-9, "figure and result file disagree"
    print(f"fig_full_paired_plans: mean Golden {vg.mean():.2f}, Flooded {vf.mean():.2f}; Golden lower on {int(np.sum(vg < vf))} of {len(routes)} routes")
    order = np.argsort(vf - vg, kind="stable")
    routes, vg, vf = [routes[i] for i in order], vg[order], vf[order]
    y = np.arange(len(routes))
    fig, ax = plt.subplots(figsize=(4.2, 5.6))
    _light_grid(ax, "x")
    ax.hlines(y, vg, vf, color="#C8C8C8", lw=1.1, zorder=1)
    ax.scatter(vg, y, color=C_GOLD, s=16, zorder=3, lw=0, label="Balanced-6400")
    ax.scatter(vf, y, color=C_FLOOD, s=16, zorder=3, lw=0, label="Hazard-heavy-6400")
    for v, c in ((vg, C_GOLD), (vf, C_FLOOD)):
        ax.axvline(v.mean(), color=c, ls="--", lw=0.9, alpha=0.75, zorder=2)
        ax.text(v.mean(), len(routes) - 0.3, " mean", color=c, fontsize=sm, ha="left", va="bottom")
    tuning = {str(r) for r in json.loads(MANIFEST.read_text())["H"]["tuning_routes_union"]}
    labels = [r + ("*" if r in OVERLAP_7 else "") + ("†" if r in tuning else "") for r in routes]
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=sm)
    ax.tick_params(axis="y", length=0, pad=2)
    ax.spines["left"].set_visible(False)
    ax.set_ylim(-0.8, len(routes) + 0.6)
    ax.set_xlim(-2, None)
    ax.set_xlabel("% of route steps with L < 1.5 m (mean of two passes)")
    ax.legend(loc="lower right", fontsize=sm, handletextpad=0.2, borderaxespad=0.3)
    figure_style.title(ax, "Near-stationary plans per route", "sorted by the difference between the checkpoints", pad=4)
    save(fig, "figure_4.png")


def fig_full_by_controller(arms):
    figure_style.apply(figure_style.size_for(5))
    sm = figure_style.SMALL * plt.rcParams["font.size"]
    import paper_reanalysis as pr
    ss, blk = pr.RUN_METRICS["standstill_pct"], pr.u_metrics()["time_blocked_pct"]
    val = lambda keys, fn: np.mean([[fn(arms[k][r]) for r in CANONICAL_44] for k in keys], axis=0)
    groups = [(("G1", "G2"), ("F1", "F2")), (("GN",), ("FN",))]
    fig, ax = plt.subplots(figsize=(4.2, 3.1))
    _light_grid(ax)
    x, w = np.arange(2), 0.34
    for j, pair in enumerate(groups):
        for i, keys in enumerate(pair):
            v, b = val(keys, ss), val(keys, blk).mean()
            m, (lo, hi) = v.mean(), route_bootstrap_ci(v)
            c, xpos = (C_GOLD, C_FLOOD)[i], x[j] + (i - 0.5) * (w + 0.03)
            ax.bar(xpos, m - b, w, color=c, edgecolor="none", zorder=2,
                   label=("Balanced-6400", "Hazard-heavy-6400")[i] if j == 0 else None)
            ax.bar(xpos, b, w, bottom=m - b, facecolor=matplotlib.colors.to_rgba(c, 0.25), edgecolor=c, hatch="////", lw=0, zorder=2)
            ax.errorbar(xpos, m, yerr=[[m - lo], [hi - m]], color="#4D4D4D", capsize=2.5, lw=0.9, capthick=0.9, zorder=3)
            print(f"fig_full_by_controller: {'+'.join(keys)}: standstill {m:.2f} %, of which blocked {b:.2f} %")
    ax.bar(0, 0, 0, facecolor=(0.5, 0.5, 0.5, 0.25), edgecolor="0.4", hatch="////", lw=0, label="of which blocked time")
    ax.set_xticks(x)
    ax.set_xticklabels(["default controller\n(mean of two passes)", "without the gate\n(one pass)"])
    ax.tick_params(axis="x", length=0)
    ax.set_ylabel("standstill time (% of route steps)")
    ax.legend(loc="upper right", fontsize=sm, handlelength=1.4, borderaxespad=0.2)
    figure_style.title(ax, "Standstill time with and without the gate", "mean over 44 routes; error bars: 95 % bootstrap intervals",
                       pad=4)
    save(fig, "figure_5.png")


def main():
    series = sys.argv[sys.argv.index("--series") + 1] if "--series" in sys.argv else "all"
    if series in ("second", "all"):
        arms = load_full()
        fig_full_extent_cdf(arms)
        fig_full_paired_plans(arms)
        fig_full_by_controller(arms)
    if series in ("first", "all"):
        figure_style.apply()
        g = load_model_data(MODEL_PREFIXES[NAME_G])
        f = load_model_data(MODEL_PREFIXES[NAME_F])
        fig_paired_standstill(g, f)
        fig_extent_cdf(g, f)
        fig_model_by_controller()
        fig_low_speed_plans()


if __name__ == "__main__":
    main()
