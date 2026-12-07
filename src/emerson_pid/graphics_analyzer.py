"""Graphical & spatial P&ID analyzer (vector + raster ink connectivity).

Used when no external Vision LLM is configured, or to cross-check extracted
relationships against the actual rendered drawing pixels.
"""

from __future__ import annotations

import math
from collections import deque
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image


def _bbox_center(b: list[float]) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _bbox_dist(a: list[float], b: list[float]) -> float:
    ax, ay = _bbox_center(a)
    bx, by = _bbox_center(b)
    return math.hypot(ax - bx, ay - by)


def _load_binary_ink(image_path: Path, max_dim: int = 800) -> Optional[np.ndarray]:
    """Load an overview/page PNG as a downsampled boolean ink mask (True = dark linework)."""
    if not image_path.exists():
        return None
    img = Image.open(image_path).convert("L")
    scale = max_dim / max(img.size)
    if scale < 1.0:
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.BILINEAR)
    arr = np.asarray(img) < 190
    # Mask out outer 3% drawing border frame so border lines don't connect everything
    h, w = arr.shape
    bh, bw = max(2, int(h * 0.03)), max(2, int(w * 0.03))
    arr[:bh, :] = False
    arr[-bh:, :] = False
    arr[:, :bw] = False
    arr[:, -bw:] = False
    # Mask out right-side title block strip (x > 0.88) if mostly frame
    return arr


def _ink_connected(mask: np.ndarray, b1: list[float], b2: list[float], max_steps: int = 12000) -> bool:
    """Check if two normalized bboxes are connected by dark linework on ``mask``."""
    h, w = mask.shape
    pad_x = max(8, int(0.045 * w))
    pad_y = max(8, int(0.055 * h))

    def to_px(b: list[float]) -> tuple[int, int, int, int]:
        x0 = max(0, min(w - 1, int(b[0] * w) - pad_x))
        y0 = max(0, min(h - 1, int(b[1] * h) - pad_y))
        x1 = max(0, min(w - 1, int(b[2] * w) + pad_x))
        y1 = max(0, min(h - 1, int(b[3] * h) + pad_y))
        return x0, y0, x1, y1

    ax0, ay0, ax1, ay1 = to_px(b1)
    bx0, by0, bx1, by1 = to_px(b2)

    # Seed BFS from all ink pixels inside/around b1's expanded perimeter
    q: deque[tuple[int, int]] = deque()
    visited = np.zeros_like(mask, dtype=bool)
    for y in range(ay0, ay1 + 1):
        for x in range(ax0, ax1 + 1):
            if mask[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))

    steps = 0
    while q and steps < max_steps:
        cy, cx = q.popleft()
        steps += 1
        if bx0 <= cx <= bx1 and by0 <= cy <= by1:
            return True
        # 8-connected + small 2px jump to bridge tiny vector gaps / arrowheads
        for dy in (-2, -1, 0, 1, 2):
            ny = cy + dy
            if not (0 <= ny < h):
                continue
            for dx in (-2, -1, 0, 1, 2):
                if dy == 0 and dx == 0:
                    continue
                nx = cx + dx
                if 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    q.append((ny, nx))
    return False


def infer_spatial_and_ink_links(
    page_dir: Path,
    equipment: list,
    instruments: list,
) -> tuple[list[dict], list[tuple[str, list[float]]]]:
    """Infer candidate equipment-to-equipment lines and instrument attachments.

    Returns ``(candidate_lines, instrument_measures)`` where every inferred link
    carries ``confidence=0.5`` and ``flow_direction='inferred'``.
    """
    mask = _load_binary_ink(page_dir / "overview.png")
    if mask is None:
        mask = _load_binary_ink(page_dir / "page.png")

    eq_with_box = [e for e in equipment if e.bbox]
    lines: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()

    if mask is not None and len(eq_with_box) >= 2:
        # Check ink connectivity between nearby equipment pairs (left-to-right / top-to-bottom order)
        ordered = sorted(eq_with_box, key=lambda e: (_bbox_center(e.bbox)[0], _bbox_center(e.bbox)[1]))
        for i, a in enumerate(ordered):
            for b in ordered[i + 1:]:
                if _bbox_dist(a.bbox, b.bbox) > 0.65:
                    continue
                pair = (a.id, b.id)
                if pair in seen_pairs:
                    continue
                if _ink_connected(mask, a.bbox, b.bbox):
                    seen_pairs.add(pair)
                    lines.append(
                        {
                            "id": f"L_INF_{len(lines) + 1}",
                            "from": a.id,
                            "to": b.id,
                            "flow_direction": "inferred",
                            "confidence": 0.5,
                            "notes": "Inferred from graphical linework continuity between bounding boxes; verify on drawing.",
                        }
                    )

    # Associate field/unknown instruments to nearest equipment if within spatial threshold
    inst_links: list[tuple[str, str]] = []
    for ins in instruments:
        if ins.measures is not None or not ins.bbox or not eq_with_box:
            continue
        nearest = min(eq_with_box, key=lambda e: _bbox_dist(ins.bbox, e.bbox))
        dist = _bbox_dist(ins.bbox, nearest.bbox)
        connected = mask is not None and _ink_connected(mask, ins.bbox, nearest.bbox, max_steps=1500)
        if connected or dist <= 0.18:
            inst_links.append((ins.id, nearest.id))

    return lines, inst_links
