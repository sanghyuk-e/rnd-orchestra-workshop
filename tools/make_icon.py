"""Draw the app's icon and write it in the three formats the two systems want.

    uv run python tools/make_icon.py

Writes `src/workshop/static/icon.png` (the page), `src/workshop/assets/icon.icns`
(the macOS .app) and `src/workshop/assets/icon.ico` (the Windows shortcut). The
outputs are committed; this is only run when the drawing changes.
"""

from __future__ import annotations

import io
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SIZE = 1024


def draw() -> Image.Image:
    fig = plt.figure(figsize=(SIZE / 100, SIZE / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.add_patch(FancyBboxPatch((0.06, 0.06), 0.88, 0.88, boxstyle="round,pad=0,rounding_size=0.2",
                                linewidth=0, facecolor="#3b4cca"))
    # Five bars of different heights: several players, one piece.
    heights = [0.26, 0.44, 0.60, 0.38, 0.50]
    width, gap = 0.092, 0.05
    left = 0.5 - (len(heights) * width + (len(heights) - 1) * gap) / 2
    for index, height in enumerate(heights):
        x = left + index * (width + gap)
        ax.add_patch(FancyBboxPatch((x, 0.5 - height / 2), width, height,
                                    boxstyle=f"round,pad=0,rounding_size={width / 2}",
                                    linewidth=0, facecolor="white"))
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", transparent=True, dpi=100)
    plt.close(fig)
    buffer.seek(0)
    return Image.open(buffer).convert("RGBA")


def main() -> None:
    image = draw()
    static = ROOT / "src" / "workshop" / "static"
    assets = ROOT / "src" / "workshop" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    image.resize((256, 256), Image.LANCZOS).save(static / "icon.png", optimize=True)
    image.save(assets / "icon.icns", format="ICNS")
    image.save(assets / "icon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])
    for path in (static / "icon.png", assets / "icon.icns", assets / "icon.ico"):
        print(path.relative_to(ROOT), path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
