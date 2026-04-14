"""
Create annotated PNGs showing each intersection crop with
classification labels overlaid on each leg for visual QA.
"""

import json
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.offsetbox import OffsetImage, AnnotationBbox
from PIL import Image
import numpy as np
from pathlib import Path

IMAGERY_DIR = Path("data/raw/imagery")
CLASSIFICATIONS_DIR = Path("data/processed/classifications")
OUTPUT_DIR = Path("data/processed/annotated")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

SAMPLE_PATH = Path("data/processed/intersections_sample.csv")

CLASS_COLORS = {
    "ladder": "#22c55e",     # green
    "parallel": "#3b82f6",   # blue
    "diagonal": "#f59e0b",   # amber
    "unmarked": "#ef4444",   # red
    "none": "#6b7280",       # gray
    "unclear": "#a855f7",    # purple
    "error": "#dc2626",      # dark red
}


def annotate_intersection(cnn: int, name: str, year: str = "2022"):
    img_path = IMAGERY_DIR / f"{cnn}_{year}.jpg"
    cls_path = CLASSIFICATIONS_DIR / f"{cnn}.json"

    if not img_path.exists() or not cls_path.exists():
        print(f"  Skipping CNN {cnn}: missing files")
        return

    img = np.array(Image.open(img_path))
    with open(cls_path) as f:
        cls = json.load(f)

    h, w = img.shape[:2]
    fig, ax = plt.subplots(1, 1, figsize=(6, 6))
    ax.imshow(img)
    ax.set_title(f"CNN {cnn}\n{name}", fontsize=11, fontweight="bold", pad=10)
    ax.axis("off")

    # Label positions for each leg (x_frac, y_frac of image)
    leg_positions = {
        "N": (0.5, 0.08),   # top center
        "S": (0.5, 0.92),   # bottom center
        "E": (0.92, 0.5),   # right center
        "W": (0.08, 0.5),   # left center
    }

    for leg, (xf, yf) in leg_positions.items():
        label = cls.get(leg, "?")
        color = CLASS_COLORS.get(label, "#ffffff")
        x, y = xf * w, yf * h

        ax.annotate(
            f"{leg}: {label}",
            xy=(x, y),
            fontsize=10,
            fontweight="bold",
            color="white",
            ha="center",
            va="center",
            bbox=dict(
                boxstyle="round,pad=0.3",
                facecolor=color,
                edgecolor="white",
                linewidth=1.5,
                alpha=0.9,
            ),
        )

    # Confidence badge bottom-right
    conf = cls.get("confidence", 0)
    notes = cls.get("notes", "")
    info_text = f"conf: {conf}"
    if notes:
        info_text += f"\n{notes[:60]}"
    ax.text(
        0.98, 0.02, info_text,
        transform=ax.transAxes,
        fontsize=8,
        color="white",
        ha="right",
        va="bottom",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="black", alpha=0.7),
    )

    # Crosshair at center
    cx, cy = w / 2, h / 2
    ax.plot(cx, cy, "+", color="yellow", markersize=15, markeredgewidth=2)

    out_path = OUTPUT_DIR / f"{cnn}_{year}_annotated.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor="black")
    plt.close(fig)
    print(f"  Saved {out_path.name}")


def main():
    df = pd.read_csv(SAMPLE_PATH)
    df.columns = df.columns.str.lower()

    print(f"Annotating {len(df)} intersections...")
    for _, row in df.iterrows():
        cnn = int(row["cnn"])
        name = f"{row['street_name_1']} & {row['street_name_2']}"
        annotate_intersection(cnn, name)

    # Also create a grid overview
    create_grid(df)


def create_grid(df: pd.DataFrame):
    """Create a 4x5 grid of all annotated crops."""
    n = len(df)
    cols, rows = 5, 4
    fig, axes = plt.subplots(rows, cols, figsize=(25, 20))
    fig.suptitle("Phase 2 Classification QA — 20 Sample Intersections",
                 fontsize=16, fontweight="bold", color="white", y=0.98)
    fig.patch.set_facecolor("#1a1a1a")

    for idx, (_, row) in enumerate(df.iterrows()):
        ax = axes[idx // cols][idx % cols]
        cnn = int(row["cnn"])
        name = f"{row['street_name_1']} & {row['street_name_2']}"

        img_path = IMAGERY_DIR / f"{cnn}_2022.jpg"
        cls_path = CLASSIFICATIONS_DIR / f"{cnn}.json"

        if not img_path.exists() or not cls_path.exists():
            ax.axis("off")
            continue

        img = np.array(Image.open(img_path))
        with open(cls_path) as f:
            cls = json.load(f)

        h, w = img.shape[:2]
        ax.imshow(img)
        ax.set_title(f"{name}\nCNN {cnn}", fontsize=7, color="white", pad=2)
        ax.axis("off")

        leg_positions = {
            "N": (0.5, 0.06),
            "S": (0.5, 0.94),
            "E": (0.94, 0.5),
            "W": (0.06, 0.5),
        }

        for leg, (xf, yf) in leg_positions.items():
            label = cls.get(leg, "?")
            color = CLASS_COLORS.get(label, "#ffffff")
            x, y = xf * w, yf * h
            ax.annotate(
                f"{leg}:{label[:3]}",
                xy=(x, y),
                fontsize=6,
                fontweight="bold",
                color="white",
                ha="center",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.2",
                    facecolor=color,
                    edgecolor="white",
                    linewidth=0.8,
                    alpha=0.9,
                ),
            )

    out_path = OUTPUT_DIR / "grid_overview.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor="#1a1a1a")
    plt.close(fig)
    print(f"\n  Saved grid overview: {out_path}")


if __name__ == "__main__":
    main()
