#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) ibis inc. / Zenith Office contributors
# Additional terms under AGPL-3.0 section 7(b): see NOTICE.
"""
Generate Zenith Office brand SVG logos, app icons (.ico / .icns / PNG),
and document-type icons matching Zenith Doc, Zenith Sheets, and Zenith Slide.
"""

from __future__ import annotations

import math
import os
import struct
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent

# Kept in lockstep with crate `new_badge_color: 0x...` values (tested by doc_icons.rs).
DOC_KINDS = {
    "DOCUMENT": (0x2F6FD6, "document", (59, 130, 246), (124, 58, 237), (239, 244, 255)),
    "SPREADSHEET": (0x1E8E3E, "spreadsheet", (16, 185, 129), (5, 150, 105), (236, 253, 245)),
    "PRESENTATION": (0xE8710A, "presentation", (249, 115, 22), (234, 88, 12), (255, 247, 237)),
}


def lerp_color(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def multi_lerp(stops: List[Tuple[float, Tuple[int, int, int]]], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            local = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return lerp_color(c0, c1, local)
    return stops[-1][1]


def make_linear_gradient(
    size: int,
    stops: List[Tuple[float, Tuple[int, int, int]]],
    angle_deg: float = 135.0,
) -> Image.Image:
    """Create a smooth RGB gradient image at `size x size`."""
    rad = math.radians(angle_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    # Build via small 256px gradient and bicubic upscale for instant high speed & smooth banding
    gsize = min(size, 256)
    img = Image.new("RGB", (gsize, gsize))
    px = img.load()
    cx, cy = (gsize - 1) / 2.0, (gsize - 1) / 2.0
    span = gsize * (abs(dx) + abs(dy)) * 0.5
    for y in range(gsize):
        for x in range(gsize):
            proj = ((x - cx) * dx + (y - cy) * dy) / max(span, 1.0)
            t = 0.5 + 0.5 * proj
            px[x, y] = multi_lerp(stops, t)
    if gsize != size:
        img = img.resize((size, size), Image.Resampling.BICUBIC)
    return img


def squircle_mask(size: int, pad: float, radius: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=radius, fill=255)
    return mask


def fill_shape_gradient(
    base: Image.Image,
    mask: Image.Image,
    stops: List[Tuple[float, Tuple[int, int, int]]],
    angle_deg: float = 135.0,
    alpha: int = 255,
) -> None:
    size = base.width
    grad = make_linear_gradient(size, stops, angle_deg).convert("RGBA")
    if alpha < 255:
        a = mask.point(lambda v: (v * alpha) // 255)
    else:
        a = mask
    grad.putalpha(a)
    base.alpha_composite(grad)


def stroke_polyline_points(
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    c1: Tuple[float, float] | None = None,
) -> List[Tuple[float, float]]:
    if c1 is None:
        return [p0, p1]
    pts = []
    steps = 28
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2 * mt * t * c1[0] + t * t * p1[0]
        y = mt * mt * p0[1] + 2 * mt * t * c1[1] + t * t * p1[1]
        pts.append((x, y))
    return pts


def _capsule_mask(
    S: int, pts: List[Tuple[float, float]], half_w: float
) -> Image.Image:
    """Rasterize a silky-smooth rounded ribbon stroke along polyline `pts`."""
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    w = max(1, int(round(half_w * 2)))
    if len(pts) >= 2:
        d.line(pts, fill=255, width=w, joint="curve")
    r = half_w
    for x, y in pts:
        d.ellipse([x - r, y - r, x + r, y + r], fill=255)
    return m


def _bezier_quad(
    p0: Tuple[float, float], p1: Tuple[float, float], p2: Tuple[float, float], steps: int = 24
) -> List[Tuple[float, float]]:
    out = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        out.append((mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0],
                    mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]))
    return out


def add_ribbon_z(
    canvas: Image.Image,
    top_stops: List[Tuple[float, Tuple[int, int, int]]],
    diag_stops: List[Tuple[float, Tuple[int, int, int]]],
    bot_stops: List[Tuple[float, Tuple[int, int, int]]],
    back_left_color: Tuple[int, int, int],
    back_right_color: Tuple[int, int, int],
    bounds: Tuple[float, float, float, float],
) -> None:
    """Draw the signature folded 3D Zenith Ribbon-Z across `bounds` with smooth capsule turns."""
    S = canvas.width
    x0, y0, x1, y1 = bounds
    w = x1 - x0
    h = y1 - y0
    half_r = h * 0.132

    def P(nx: float, ny: float) -> Tuple[float, float]:
        return (x0 + nx * w, y0 + ny * h)

    # 1) Back-wrap tabs (left upper curl & right lower curl)
    tab_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    td = ImageDraw.Draw(tab_layer)
    td.polygon([P(0.08, 0.13), P(0.18, 0.04), P(0.19, 0.37), P(0.01, 0.25)], fill=(*back_left_color, 255))
    td.polygon([P(0.83, 0.62), P(0.99, 0.72), P(0.93, 0.90), P(0.81, 0.95)], fill=(*back_right_color, 255))
    canvas.alpha_composite(tab_layer)

    # Smooth ribbon stroke masks (top bar, bottom bar, diagonal slash)
    m_top = _capsule_mask(S, _bezier_quad(P(0.09, 0.145), P(0.55, 0.14), P(0.84, 0.145), 16), half_r)
    m_bot = _capsule_mask(S, _bezier_quad(P(0.27, 0.855), P(0.60, 0.86), P(0.89, 0.855), 16) + [P(0.93, 0.78)], half_r)
    m_diag = _capsule_mask(
        S,
        _bezier_quad(P(0.84, 0.155), P(0.57, 0.49), P(0.27, 0.845), 24),
        half_r * 1.03,
    )

    z_mask = ImageChops.lighter(ImageChops.lighter(m_top, m_bot), m_diag)

    # Ambient drop shadow behind Z ribbon
    shadow = Image.new("RGBA", (S, S), (15, 23, 42, 0))
    shadow.putalpha(z_mask.point(lambda v: int(v * 0.24)))
    shadow = shadow.transform(
        (S, S), Image.Transform.AFFINE, (1, 0, 0, 0, 1, -S * 0.014), resample=Image.Resampling.BILINEAR
    ).filter(ImageFilter.GaussianBlur(radius=max(1.0, S * 0.018)))
    canvas.alpha_composite(shadow)

    # Paint layers back-to-front
    fill_shape_gradient(canvas, m_top, top_stops, angle_deg=0.0)
    fill_shape_gradient(canvas, m_bot, bot_stops, angle_deg=0.0)

    # Soft fold crease shadow where diagonal crosses over bars
    crease = Image.new("RGBA", (S, S), (15, 23, 42, 0))
    crease.putalpha(m_diag.point(lambda v: int(v * 0.22)))
    crease = crease.filter(ImageFilter.GaussianBlur(radius=max(1.0, S * 0.014)))
    bars_union = ImageChops.lighter(m_top, m_bot)
    crease.putalpha(ImageChops.multiply(crease.getchannel("A"), bars_union))
    canvas.alpha_composite(crease)

    fill_shape_gradient(canvas, m_diag, diag_stops, angle_deg=132.0)

    # Crisp specular highlight along top edge & diagonal leading edge
    hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hld = ImageDraw.Draw(hl)
    hld.line([P(0.10, 0.04), P(0.84, 0.04)], fill=(255, 255, 255, 70), width=max(1, int(S * 0.008)))
    hld.line([P(0.76, 0.10), P(0.20, 0.78)], fill=(255, 255, 255, 65), width=max(1, int(S * 0.009)))
    hl.putalpha(ImageChops.multiply(hl.getchannel("A"), z_mask))
    canvas.alpha_composite(hl)


def render_app_badge_base(S: int, with_squircle: bool = True, tint: Tuple[int, int, int] = (238, 243, 250)) -> Image.Image:
    """Create the clean rounded squircle plate."""
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if not with_squircle:
        return img
    pad = S * 0.055
    rad = S * 0.22
    mask = squircle_mask(S, pad, rad)
    # Soft drop shadow behind squircle
    sh = Image.new("RGBA", (S, S), (15, 23, 42, 0))
    sh.putalpha(mask.point(lambda v: int(v * 0.16)))
    sh = sh.transform(
        (S, S), Image.Transform.AFFINE, (1, 0, 0, 0, 1, -S * 0.012), resample=Image.Resampling.BILINEAR
    ).filter(ImageFilter.GaussianBlur(radius=max(1.0, S * 0.016)))
    img.alpha_composite(sh)
    fill_shape_gradient(
        img,
        mask,
        [(0.0, (255, 255, 255)), (0.65, (246, 249, 253)), (1.0, tint)],
        angle_deg=135.0,
    )
    # Thin subtle highlight border
    bd = ImageDraw.Draw(img)
    bd.rounded_rectangle(
        [pad, pad, S - pad, S - pad],
        radius=rad,
        outline=(210, 222, 238, 210),
        width=max(1, int(S * 0.012)),
    )
    return img


def render_zenith_doc_icon(S: int = 1024) -> Image.Image:
    img = render_app_badge_base(S, with_squircle=True, tint=(236, 242, 254))
    draw = ImageDraw.Draw(img)
    # Document page silhouette
    x0, y0, x1, y1 = S * 0.24, S * 0.16, S * 0.77, S * 0.84
    fold = S * 0.13
    bw = max(2, int(S * 0.026))
    r = S * 0.045

    page_mask = Image.new("L", (S, S), 0)
    pd = ImageDraw.Draw(page_mask)
    pd.polygon(
        [
            (x0 + r, y0),
            (x1 - fold, y0),
            (x1, y0 + fold),
            (x1, y1 - r),
            (x1 - r, y1),
            (x0 + r, y1),
            (x0, y1 - r),
            (x0, y0 + r),
        ],
        fill=255,
    )
    pd.pieslice([x0, y0, x0 + 2 * r, y0 + 2 * r], 180, 270, fill=255)
    pd.pieslice([x0, y1 - 2 * r, x0 + 2 * r, y1], 90, 180, fill=255)
    pd.pieslice([x1 - 2 * r, y1 - 2 * r, x1, y1], 0, 90, fill=255)
    fill_shape_gradient(img, page_mask, [(0.0, (255, 255, 255)), (1.0, (238, 243, 255))], angle_deg=135.0)

    # Border gradient mask
    outer_pts = [(x0, y0), (x1 - fold, y0), (x1, y0 + fold), (x1, y1), (x0, y1), (x0, y0)]
    stroke_m = Image.new("L", (S, S), 0)
    sd = ImageDraw.Draw(stroke_m)
    sd.rounded_rectangle([x0, y0, x1, y1], radius=r, outline=255, width=bw)
    # Clear top-right corner & draw dog-ear triangle
    sd.rectangle([x1 - fold, y0 - bw, x1 + bw, y0 + fold], fill=0)
    sd.line([(x1 - fold, y0 + bw * 0.45), (x1 - bw * 0.45, y0 + fold)], fill=255, width=bw)
    fill_shape_gradient(img, stroke_m, [(0.0, (37, 99, 235)), (1.0, (124, 58, 237))], angle_deg=135.0)
    # Dog-ear fill
    draw.polygon([(x1 - fold, y0), (x1, y0 + fold), (x1 - fold, y0 + fold)], fill=(96, 135, 250, 235))

    # Faint document lines
    for i, w_frac in enumerate([0.24, 0.32, 0.28, 0.34, 0.22]):
        ly = y0 + S * (0.10 + i * 0.088)
        draw.rounded_rectangle(
            [x0 + S * 0.075, ly, x0 + S * (0.075 + w_frac), ly + S * 0.032],
            radius=S * 0.015,
            fill=(199, 210, 238, 230),
        )

    add_ribbon_z(
        img,
        top_stops=[(0.0, (14, 165, 233)), (1.0, (59, 130, 246))],
        diag_stops=[(0.0, (37, 99, 235)), (0.55, (99, 102, 241)), (1.0, (124, 58, 237))],
        bot_stops=[(0.0, (59, 130, 246)), (0.45, (109, 40, 217)), (1.0, (139, 92, 246))],
        back_left_color=(2, 132, 199),
        back_right_color=(91, 33, 182),
        bounds=(S * 0.16, S * 0.33, S * 0.85, S * 0.72),
    )
    return img


def render_zenith_sheets_icon(S: int = 1024) -> Image.Image:
    img = render_app_badge_base(S, with_squircle=True, tint=(234, 249, 242))
    draw = ImageDraw.Draw(img)
    x0, y0, x1, y1 = S * 0.24, S * 0.16, S * 0.77, S * 0.84
    fold = S * 0.13
    bw = max(2, int(S * 0.026))
    r = S * 0.045

    page_mask = Image.new("L", (S, S), 0)
    pd = ImageDraw.Draw(page_mask)
    pd.polygon(
        [
            (x0 + r, y0),
            (x1 - fold, y0),
            (x1, y0 + fold),
            (x1, y1 - r),
            (x1 - r, y1),
            (x0 + r, y1),
            (x0, y1 - r),
            (x0, y0 + r),
        ],
        fill=255,
    )
    pd.pieslice([x0, y0, x0 + 2 * r, y0 + 2 * r], 180, 270, fill=255)
    pd.pieslice([x0, y1 - 2 * r, x0 + 2 * r, y1], 90, 180, fill=255)
    pd.pieslice([x1 - 2 * r, y1 - 2 * r, x1, y1], 0, 90, fill=255)
    fill_shape_gradient(img, page_mask, [(0.0, (255, 255, 255)), (1.0, (232, 248, 240))], angle_deg=135.0)

    # Spreadsheet soft header + cells clipped to page
    cells = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cells)
    cd.rectangle([x0, y0, x1, y0 + S * 0.14], fill=(167, 243, 208, 175))
    cd.rectangle([x0, y0 + S * 0.14, x0 + S * 0.15, y1], fill=(209, 250, 229, 150))
    grid_w = max(1, int(S * 0.009))
    for i in range(1, 4):
        gx = x0 + (x1 - x0) * (i / 3.2)
        cd.line([(gx, y0 + S * 0.04), (gx, y1 - S * 0.03)], fill=(167, 227, 198, 190), width=grid_w)
    for j in range(1, 6):
        gy = y0 + S * (0.14 + j * 0.095)
        cd.line([(x0 + S * 0.03, gy), (x1 - S * 0.03, gy)], fill=(167, 227, 198, 190), width=grid_w)
    cells.putalpha(ImageChops.multiply(cells.getchannel("A"), page_mask))
    img.alpha_composite(cells)

    stroke_m = Image.new("L", (S, S), 0)
    sd = ImageDraw.Draw(stroke_m)
    sd.rounded_rectangle([x0, y0, x1, y1], radius=r, outline=255, width=bw)
    sd.rectangle([x1 - fold, y0 - bw, x1 + bw, y0 + fold], fill=0)
    sd.line([(x1 - fold, y0 + bw * 0.45), (x1 - bw * 0.45, y0 + fold)], fill=255, width=bw)
    fill_shape_gradient(img, stroke_m, [(0.0, (16, 185, 129)), (1.0, (5, 150, 105))], angle_deg=135.0)
    draw.polygon([(x1 - fold, y0), (x1, y0 + fold), (x1 - fold, y0 + fold)], fill=(52, 211, 153, 235))

    add_ribbon_z(
        img,
        top_stops=[(0.0, (14, 165, 233)), (1.0, (59, 130, 246))],
        diag_stops=[(0.0, (59, 130, 246)), (0.45, (99, 102, 241)), (0.8, (16, 185, 129)), (1.0, (5, 150, 105))],
        bot_stops=[(0.0, (14, 165, 233)), (0.45, (16, 185, 129)), (1.0, (5, 150, 105))],
        back_left_color=(2, 132, 199),
        back_right_color=(4, 120, 87),
        bounds=(S * 0.16, S * 0.33, S * 0.85, S * 0.72),
    )
    return img


def render_zenith_slide_icon(S: int = 1024) -> Image.Image:
    img = render_app_badge_base(S, with_squircle=True, tint=(255, 243, 235))
    draw = ImageDraw.Draw(img)
    x0, y0, x1, y1 = S * 0.18, S * 0.24, S * 0.82, S * 0.75
    bw = max(2, int(S * 0.025))
    r = S * 0.042

    # Board fill
    board_m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(board_m).rounded_rectangle([x0, y0, x1, y1], radius=r, fill=255)
    fill_shape_gradient(img, board_m, [(0.0, (255, 255, 255)), (1.0, (255, 244, 234))], angle_deg=135.0)

    # Orange frame + top rail + bottom stand knob & pull ring
    draw.rounded_rectangle([x0, y0, x1, y1], radius=r, outline=(234, 88, 12, 255), width=bw)
    draw.rounded_rectangle([x0 - S * 0.04, y0 - S * 0.03, x1 + S * 0.04, y0 + S * 0.035], radius=S * 0.025, fill=(249, 115, 22, 255))
    draw.rounded_rectangle([S * 0.46, y0 - S * 0.075, S * 0.54, y0], radius=S * 0.025, fill=(249, 115, 22, 255))
    draw.line([(S * 0.50, y1), (S * 0.50, y1 + S * 0.05)], fill=(234, 88, 12, 255), width=max(2, int(S * 0.024)))
    rr = S * 0.035
    draw.ellipse([S * 0.50 - rr, y1 + S * 0.045, S * 0.50 + rr, y1 + S * 0.045 + 2 * rr], outline=(234, 88, 12, 255), width=max(2, int(S * 0.020)))

    # Inside board: pie chart left + 3 rising bars right
    px0, py0, px1, py1 = S * 0.26, S * 0.46, S * 0.39, S * 0.59
    draw.pieslice([px0, py0, px1, py1], 30, 290, fill=(249, 115, 22, 235))
    draw.pieslice([px0 + S * 0.015, py0 - S * 0.015, px1 + S * 0.015, py1 - S * 0.015], 295, 20, fill=(251, 146, 60, 235))
    for idx, bh in enumerate([0.07, 0.11, 0.16]):
        bx = S * (0.61 + idx * 0.055)
        draw.rounded_rectangle([bx, S * 0.62 - S * bh, bx + S * 0.035, S * 0.62], radius=S * 0.01, fill=(249, 115, 22, 235))

    add_ribbon_z(
        img,
        top_stops=[(0.0, (14, 165, 233)), (1.0, (59, 130, 246))],
        diag_stops=[(0.0, (59, 130, 246)), (0.45, (124, 58, 237)), (0.8, (249, 115, 22)), (1.0, (234, 88, 12))],
        bot_stops=[(0.0, (59, 130, 246)), (0.40, (249, 115, 22)), (1.0, (234, 88, 12))],
        back_left_color=(2, 132, 199),
        back_right_color=(194, 65, 12),
        bounds=(S * 0.15, S * 0.32, S * 0.85, S * 0.70),
    )
    return img


def render_zenith_main_app_icon(S: int = 1024, with_squircle: bool = True) -> Image.Image:
    img = render_app_badge_base(S, with_squircle=with_squircle, tint=(232, 240, 254))
    bounds = (S * 0.16, S * 0.21, S * 0.84, S * 0.79) if with_squircle else (S * 0.08, S * 0.14, S * 0.92, S * 0.86)
    add_ribbon_z(
        img,
        top_stops=[(0.0, (14, 165, 233)), (1.0, (37, 99, 235))],
        diag_stops=[(0.0, (37, 99, 235)), (0.5, (79, 70, 229)), (1.0, (124, 58, 237))],
        bot_stops=[(0.0, (59, 130, 246)), (0.5, (109, 40, 217)), (1.0, (139, 92, 246))],
        back_left_color=(3, 105, 161),
        back_right_color=(91, 33, 182),
        bounds=bounds,
    )
    return img


# ---------------- Pure-Python TTF Bezier Outline Extractor ----------------

def _read_u16(data: bytes, off: int) -> int:
    return struct.unpack_from(">H", data, off)[0]


def _read_i16(data: bytes, off: int) -> int:
    return struct.unpack_from(">h", data, off)[0]


def _read_u32(data: bytes, off: int) -> int:
    return struct.unpack_from(">I", data, off)[0]


class TrueTypeFont:
    def __init__(self, path: str) -> None:
        self.data = Path(path).read_bytes()
        num_tables = _read_u16(self.data, 4)
        self.tables: Dict[str, Tuple[int, int]] = {}
        for i in range(num_tables):
            rec = 12 + i * 16
            tag = self.data[rec : rec + 4].decode("latin1")
            off = _read_u32(self.data, rec + 8)
            length = _read_u32(self.data, rec + 12)
            self.tables[tag] = (off, length)

        head_off = self.tables["head"][0]
        self.units_per_em = _read_u16(self.data, head_off + 18)
        self.index_to_loc_format = _read_i16(self.data, head_off + 50)
        hhea_off = self.tables["hhea"][0]
        self.num_hmetrics = _read_u16(self.data, hhea_off + 34)
        self.loca_off = self.tables["loca"][0]
        self.glyf_off = self.tables["glyf"][0]
        self.hmtx_off = self.tables["hmtx"][0]
        self.cmap = self._parse_cmap()

    def _parse_cmap(self) -> Dict[int, int]:
        cmap_off = self.tables["cmap"][0]
        num_sub = _read_u16(self.data, cmap_off + 2)
        sub_off = None
        for i in range(num_sub):
            rec = cmap_off + 4 + i * 8
            pid, eid, rel = _read_u16(self.data, rec), _read_u16(self.data, rec + 2), _read_u32(self.data, rec + 4)
            if (pid == 3 and eid == 1) or (pid == 0 and eid in (3, 4)):
                sub_off = cmap_off + rel
                if _read_u16(self.data, sub_off) == 4:
                    break
        assert sub_off is not None, "No format-4 cmap table found"
        fmt = _read_u16(self.data, sub_off)
        assert fmt == 4, f"Unsupported cmap format {fmt}"
        seg_count = _read_u16(self.data, sub_off + 6) // 2
        end_off = sub_off + 14
        start_off = end_off + 2 * seg_count + 2
        delta_off = start_off + 2 * seg_count
        range_off = delta_off + 2 * seg_count
        mapping: Dict[int, int] = {}
        for i in range(seg_count):
            end_c = _read_u16(self.data, end_off + 2 * i)
            start_c = _read_u16(self.data, start_off + 2 * i)
            delta = _read_i16(self.data, delta_off + 2 * i)
            ro = _read_u16(self.data, range_off + 2 * i)
            if start_c == 0xFFFF:
                continue
            for code in range(start_c, min(end_c + 1, 128)):
                if ro == 0:
                    gid = (code + delta) & 0xFFFF
                else:
                    idx_addr = range_off + 2 * i + ro + 2 * (code - start_c)
                    gid = _read_u16(self.data, idx_addr)
                    if gid != 0:
                        gid = (gid + delta) & 0xFFFF
                mapping[code] = gid
        return mapping

    def advance_width(self, ch: str) -> int:
        gid = self.cmap.get(ord(ch), 0)
        if gid < self.num_hmetrics:
            return _read_u16(self.data, self.hmtx_off + gid * 4)
        return _read_u16(self.data, self.hmtx_off + (self.num_hmetrics - 1) * 4)

    def glyph_contours(self, ch: str) -> List[List[Tuple[float, float, bool]]]:
        gid = self.cmap.get(ord(ch), 0)
        if self.index_to_loc_format == 0:
            g0 = _read_u16(self.data, self.loca_off + gid * 2) * 2
            g1 = _read_u16(self.data, self.loca_off + (gid + 1) * 2) * 2
        else:
            g0 = _read_u32(self.data, self.loca_off + gid * 4)
            g1 = _read_u32(self.data, self.loca_off + (gid + 1) * 4)
        if g0 == g1:
            return []
        off = self.glyf_off + g0
        n_contours = _read_i16(self.data, off)
        if n_contours <= 0:
            return []
        end_pts = [_read_u16(self.data, off + 10 + 2 * i) for i in range(n_contours)]
        ins_len = _read_u16(self.data, off + 10 + 2 * n_contours)
        p = off + 12 + 2 * n_contours + ins_len
        total_pts = end_pts[-1] + 1

        flags: List[int] = []
        while len(flags) < total_pts:
            f = self.data[p]
            p += 1
            flags.append(f)
            if f & 8:
                rep = self.data[p]
                p += 1
                flags.extend([f] * rep)

        xs: List[int] = []
        cur = 0
        for f in flags:
            if f & 2:
                dx = self.data[p]
                p += 1
                if not (f & 16):
                    dx = -dx
                cur += dx
            elif not (f & 16):
                cur += _read_i16(self.data, p)
                p += 2
            xs.append(cur)

        ys: List[int] = []
        cur = 0
        for f in flags:
            if f & 4:
                dy = self.data[p]
                p += 1
                if not (f & 32):
                    dy = -dy
                cur += dy
            elif not (f & 32):
                cur += _read_i16(self.data, p)
                p += 2
            ys.append(cur)

        contours: List[List[Tuple[float, float, bool]]] = []
        start = 0
        for end in end_pts:
            pts = [(float(xs[i]), float(ys[i]), bool(flags[i] & 1)) for i in range(start, end + 1)]
            contours.append(pts)
            start = end + 1
        return contours

    def svg_path_for_text(
        self, text: str, x_start: float, baseline_y: float, px_size: float, tracking: float = 0.0
    ) -> Tuple[str, float]:
        scale = px_size / self.units_per_em
        pen_x = x_start
        parts: List[str] = []
        for ch in text:
            for c in self.glyph_contours(ch):
                if not c:
                    continue
                # Expand implicit midpoints between two consecutive off-curve points
                expanded: List[Tuple[float, float, bool]] = []
                n = len(c)
                for i in range(n):
                    p_curr = c[i]
                    p_next = c[(i + 1) % n]
                    expanded.append(p_curr)
                    if not p_curr[2] and not p_next[2]:
                        expanded.append(((p_curr[0] + p_next[0]) / 2.0, (p_curr[1] + p_next[1]) / 2.0, True))
                # Rotate so we start on an on-curve point
                on_idx = next((i for i, pt in enumerate(expanded) if pt[2]), 0)
                seq = expanded[on_idx:] + expanded[:on_idx]

                def sx(vx: float) -> float:
                    return pen_x + vx * scale

                def sy(vy: float) -> float:
                    return baseline_y - vy * scale

                parts.append(f"M{sx(seq[0][0]):.2f},{sy(seq[0][1]):.2f}")
                i = 1
                m = len(seq)
                while i < m:
                    pt = seq[i]
                    if pt[2]:
                        parts.append(f"L{sx(pt[0]):.2f},{sy(pt[1]):.2f}")
                        i += 1
                    else:
                        nxt = seq[(i + 1) % m]
                        parts.append(f"Q{sx(pt[0]):.2f},{sy(pt[1]):.2f} {sx(nxt[0]):.2f},{sy(nxt[1]):.2f}")
                        i += 2
                parts.append("Z")
            pen_x += self.advance_width(ch) * scale + tracking
        return "".join(parts), pen_x


def build_logo_svg(width_attr: str, height_attr: str, view_w: int = 600, view_h: int = 133) -> str:
    bold = TrueTypeFont(r"C:\Windows\Fonts\segoeuib.ttf")
    semi = TrueTypeFont(r"C:\Windows\Fonts\segoeui.ttf")

    zenith_d, x_after_z = bold.svg_path_for_text("Zenith", x_start=146.0, baseline_y=92.0, px_size=74.0, tracking=-0.8)
    office_d, _ = semi.svg_path_for_text("Office", x_start=x_after_z + 18.0, baseline_y=92.0, px_size=74.0, tracking=-0.5)

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg width="{width_attr}" height="{height_attr}" viewBox="0 0 {view_w} {view_h}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="zPlate" x1="8" y1="8" x2="122" y2="125" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="100%" stop-color="#EBF2FC"/>
    </linearGradient>
    <linearGradient id="zTop" x1="25" y1="30" x2="105" y2="54" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#0EA5E9"/>
      <stop offset="100%" stop-color="#2563EB"/>
    </linearGradient>
    <linearGradient id="zDiag" x1="95" y1="31" x2="35" y2="103" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2563EB"/>
      <stop offset="55%" stop-color="#4F46E5"/>
      <stop offset="100%" stop-color="#7C3AED"/>
    </linearGradient>
    <linearGradient id="zBot" x1="25" y1="82" x2="108" y2="105" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#3B82F6"/>
      <stop offset="55%" stop-color="#6D28D9"/>
      <stop offset="100%" stop-color="#8B5CF6"/>
    </linearGradient>
  </defs>
  <!-- Squircle mark -->
  <rect x="8" y="8" width="117" height="117" rx="28" fill="url(#zPlate)" stroke="#CBD5E1" stroke-width="2"/>
  <!-- Left & right back folds -->
  <polygon points="27,36 42,27 42,58 20,48" fill="#0369A1"/>
  <polygon points="90,74 113,84 106,101 91,105" fill="#5B21B6"/>
  <!-- Top horizontal ribbon (smooth rounded stroke) -->
  <line x1="31" y1="40" x2="96" y2="40" stroke="url(#zTop)" stroke-width="22" stroke-linecap="round"/>
  <!-- Bottom horizontal ribbon -->
  <path d="M 38 92 L 99 92 L 103 84" stroke="url(#zBot)" stroke-width="22" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
  <!-- Diagonal ribbon sweep -->
  <line x1="95" y1="41" x2="39" y2="91" stroke="url(#zDiag)" stroke-width="23" stroke-linecap="round"/>
  <!-- Wordmark ("Zenith Office"): rgb(0,40,76) / rgb(0,40,77) auto-inverts cleanly in GPUI dark mode -->
  <path d="{zenith_d}" fill="rgb(0,40,76)"/>
  <path d="{office_d}" fill="rgb(0,40,77)"/>
</svg>
'''


def save_ico(master: Image.Image, out_path: Path, sizes: List[int]) -> None:
    master.save(out_path, format="ICO", sizes=[(s, s) for s in sizes])


def main() -> None:
    # 1) Generate document / spreadsheet / presentation icons (16..1024.png, .ico, .icns)
    doc_dir = ROOT / "crates" / "ibis-office-app" / "icons" / "doc"
    renderers = {
        "document": render_zenith_doc_icon,
        "spreadsheet": render_zenith_sheets_icon,
        "presentation": render_zenith_slide_icon,
    }
    png_sizes = [16, 32, 48, 64, 128, 256, 512, 1024]
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]

    for kind, fn in renderers.items():
        master = fn(1024)
        kdir = doc_dir / kind
        kdir.mkdir(parents=True, exist_ok=True)
        for sz in png_sizes:
            resized = master if sz == 1024 else master.resize((sz, sz), Image.Resampling.LANCZOS)
            resized.save(kdir / f"{sz}.png", format="PNG")
        save_ico(master, doc_dir / f"{kind}.ico", ico_sizes)
        master.save(doc_dir / f"{kind}.icns", format="ICNS")
        print(f"Generated doc icons for {kind}")

    # 2) Generate main Zenith Office app icon (Windows ICO + macOS PNG/ICNS + Linux transparent PNGs)
    app_squircle = render_zenith_main_app_icon(1024, with_squircle=True)
    app_transparent = render_zenith_main_app_icon(1024, with_squircle=True)

    win_dir = ROOT / "crates" / "ibis-office-app" / "windows"
    save_ico(app_squircle, win_dir / "ibisOffice.ico", ico_sizes)
    save_ico(app_transparent, win_dir / "ibisOffice_transparent.ico", ico_sizes)

    mac_dir = ROOT / "crates" / "ibis-office-app" / "macos"
    app_squircle.save(mac_dir / "AppIcon.png", format="PNG")
    app_squircle.save(mac_dir / "AppIcon.icns", format="ICNS")

    ico_png_dir = ROOT / "crates" / "ibis-office-shell" / "logo" / "png" / "ico"
    for sz in [16, 24, 32, 48, 256]:
        im = app_squircle.resize((sz, sz), Image.Resampling.LANCZOS)
        im.save(ico_png_dir / f"ibisOffice_icon_win_{sz}px.png", format="PNG")
        im.save(ico_png_dir / f"ibisOffice_icon_win_{sz}px_transparent.png", format="PNG")
    print("Generated Zenith Office app icons")

    # 3) Generate SVG horizontal logos (in-app GPUI + README)
    in_app_svg = build_logo_svg("99.25", "22")
    (ROOT / "crates" / "ibis-office-shell" / "logo" / "ibisOffice_logo.svg").write_text(in_app_svg, encoding="utf-8")

    readme_svg = build_logo_svg("600", "133")
    (ROOT / "asset" / "ibisOffice_svg_logo_for_light.svg").write_text(readme_svg, encoding="utf-8")
    (ROOT / "asset" / "zenith_office_logo.svg").write_text(readme_svg, encoding="utf-8")
    print("Generated Zenith Office SVG logos")


if __name__ == "__main__":
    main()
