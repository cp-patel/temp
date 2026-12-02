"""Shared matplotlib style so every notebook reads as one system.

Categorical colours follow a fixed order (never cycled past 3 on scatter-like
charts); sequential = one hue light->dark; grids and axes are recessive.
"""
import matplotlib as mpl

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
NEUTRAL = "#8a8a8a"
TEXT = "#191919"
TEXT_2 = "#666666"
SEQ_CMAP = "Blues"


def use_style():
    mpl.rcParams.update({
        "figure.dpi": 90, "savefig.dpi": 110, "figure.figsize": (9, 4.2),
        "axes.prop_cycle": mpl.cycler(color=SERIES),
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.edgecolor": "#c8c8c8", "axes.labelcolor": TEXT_2, "axes.titlecolor": TEXT,
        "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.grid": True, "grid.color": "#ececec", "grid.linewidth": 0.8,
        "xtick.color": TEXT_2, "ytick.color": TEXT_2, "lines.linewidth": 2.0,
        "legend.frameon": False, "font.size": 10,
    })


def note(ax, text):
    """Small caption under a chart: what the reader should take from it."""
    ax.annotate(text, xy=(0, -0.2), xycoords="axes fraction", fontsize=9, color=TEXT_2, va="top")
