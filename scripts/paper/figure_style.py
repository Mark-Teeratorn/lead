"""One look for every figure of the paper and the supplement, taken from Figure 1 (scripts/paper/make_pipeline_figures.py).

apply() sets the font, sizes, axis and legend style; title() puts a bold title with an optional grey detail line above
an axes. Model colours are those used throughout the paper.
"""
import matplotlib.pyplot as plt
from matplotlib.transforms import offset_copy

INK, SUB, AXIS = "#222222", "#3F3F3F", "#3A3A3A"
C_BAL, C_HAZ, C_DEC, C_BASE = "#0072B2", "#D55E00", "#009E73", "#595959"
FS = 10


def apply(fs=FS):
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": fs, "text.color": INK,
        "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": AXIS, "axes.linewidth": 0.8,
        "axes.labelcolor": INK, "axes.titlesize": fs, "axes.titleweight": "bold", "axes.titlecolor": INK,
        "xtick.color": AXIS, "ytick.color": AXIS, "xtick.labelcolor": INK, "ytick.labelcolor": INK,
        "xtick.major.width": 0.8, "ytick.major.width": 0.8,
        "legend.frameon": False, "legend.fontsize": fs - 1, "legend.labelcolor": INK,
        "savefig.dpi": 300, "svg.hashsalt": "0"})


def title(ax, text, sub=None, color=INK, fs=FS, x=0.0, ha="left", pad=4):
    """Bold title, with an optional grey detail line (or lines) under it, above the axes."""
    lines = sub.count("\n") + 1 if sub else 0
    if sub:
        ax.text(x, 1, sub, transform=offset_copy(ax.transAxes, fig=ax.figure, y=pad, units="points"), ha=ha, va="bottom",
                fontsize=fs - 1, color=SUB, linespacing=1.25)
    ax.text(x, 1, text, transform=offset_copy(ax.transAxes, fig=ax.figure, y=pad + lines * (fs - 1) * 1.3, units="points"),
            ha=ha, va="bottom", fontsize=fs, weight="bold", color=color)
