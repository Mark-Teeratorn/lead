"""One look for every figure of the paper and the supplement, taken from Figure 1 (scripts/paper/make_pipeline_figures.py).

apply(fs) sets the font, sizes, axis and legend style (size_for(n) gives fs for Figure n); title() puts a bold title with an optional grey detail line above
an axes. Model colours are those used throughout the paper.
"""
import matplotlib.pyplot as plt
from matplotlib.transforms import offset_copy

INK, SUB, AXIS = "#222222", "#3F3F3F", "#3A3A3A"
C_BAL, C_HAZ, C_DEC, C_BASE = "#0072B2", "#D55E00", "#009E73", "#595959"
FS = 10
SMALL = 0.95          # legends, notes and detail lines, relative to the main text

# Every figure prints its text at the size of Figure 5's labels in the IEEE Access PDF: 10 pt drawn, printed at
# 300 / 496 = 0.605 of its size (about 6 pt). LaTeX scales each figure to the column or page width; SCALE is that factor,
# measured as 300 / x-ppi with `pdfimages -list` on docs/latex_ieeeaccess/manuscript_ieeeaccess.pdf.
PRINT_PT = 10 * 0.605
SCALE = {1: 0.668, 2: 0.658, 3: 0.573, 4: 0.523, 5: 0.605}


def size_for(figure):
    """Main font size (pt, as drawn) of a figure so that its text prints at PRINT_PT."""
    return PRINT_PT / SCALE[figure]


def apply(fs=FS):
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": fs, "text.color": INK,
        "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": AXIS, "axes.linewidth": 0.8,
        "axes.labelcolor": INK, "axes.titlesize": fs, "axes.titleweight": "bold", "axes.titlecolor": INK,
        "xtick.color": AXIS, "ytick.color": AXIS, "xtick.labelcolor": INK, "ytick.labelcolor": INK,
        "xtick.major.width": 0.8, "ytick.major.width": 0.8,
        "legend.frameon": False, "legend.fontsize": SMALL * fs, "legend.labelcolor": INK,
        "savefig.dpi": 300, "svg.hashsalt": "0"})


def title(ax, text, sub=None, color=INK, fs=None, x=0.0, ha="left", pad=4):
    """Bold title, with an optional grey detail line (or lines) under it, above the axes."""
    fs = fs or plt.rcParams["font.size"]
    lines = sub.count("\n") + 1 if sub else 0
    if sub:
        ax.text(x, 1, sub, transform=offset_copy(ax.transAxes, fig=ax.figure, y=pad, units="points"), ha=ha, va="bottom",
                fontsize=SMALL * fs, color=SUB, linespacing=1.25)
    ax.text(x, 1, text, transform=offset_copy(ax.transAxes, fig=ax.figure, y=pad + lines * SMALL * fs * 1.3, units="points"),
            ha=ha, va="bottom", fontsize=fs, weight="bold", color=color)
