from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt

from ch3_eda import config


def setup_style():
    plt.rcParams.update(
        {
            "figure.figsize": (9, 5.5),
            "figure.dpi": 120,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "font.family": "DejaVu Sans",
            "axes.unicode_minus": False,
        }
    )


def save_figure(fig, number, slug):
    if not str(number).startswith("f3_"):
        raise ValueError("Figure numbers must start with 'f3_'")
    config.FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    path = config.FIGURES_DIR / f"{number}_{slug}.png"
    fig.savefig(path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return path
