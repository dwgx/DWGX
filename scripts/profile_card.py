"""Render the neofetch card: portrait on the left, profile and live GitHub data on the right.

Supports three portrait render styles via CLI (`python scripts/profile_card.py --style ...`):
  - blocks   (default): seamless 124x132 defringed matrix with dedicated eye-clarity palette
  - halftone : industrial dot-matrix monochrome
  - ascii    : high-density tightly cropped graphite ASCII with facial contrast stretch
"""

import argparse
import json
import re
import urllib.error
import urllib.request
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from html import escape
from itertools import groupby
from pathlib import Path
from unicodedata import east_asian_width


PORTRAITS = Path(__file__).resolve().with_name('profile_portraits')
CARD_ASSETS = 'https://raw.githubusercontent.com/dwgx/DWGX/main/assets'
MONO = "ui-monospace,SFMono-Regular,Consolas,'Liberation Mono',Menlo,monospace"
JST = timezone(timedelta(hours=9))

THEMES = {
    'dark': {
        'bg': '#0d1117',
        'border': '#262c36',
        'text': '#e6edf3',
        'prompt': '#e6edf3',
        'key': '#d8a657',
        'value': '#c9d1d9',
        'value_soft': '#9ecbff',
        'dim': '#484f58',
        'bar_empty': '#21262d',
        'bars': ('#6e5426', '#9e7632', '#d8a657', '#f0c674'),
        'ink': ('#282f38', '#414a56', '#616c7a', '#8894a2', '#b4bec9', '#e1e7ee'),
    },
    'light': {
        'bg': '#ffffff',
        'border': '#d0d7de',
        'text': '#1f2328',
        'prompt': '#1f2328',
        'key': '#9a6700',
        'value': '#24292f',
        'value_soft': '#0969da',
        'dim': '#afb8c1',
        'bar_empty': '#eaeef2',
        'bars': ('#d4b475', '#b88a34', '#9a6700', '#704800'),
        'ink': ('#c5ccd4', '#9aa4b0', '#76808c', '#57606a', '#3b434b', '#1f2328'),
    },
}

SIZE, ADVANCE, LINE = 13.4, 7.9, 19.5
FALLBACK_COLS, FALLBACK_W, FALLBACK_H, FALLBACK_SIZE = 66, 5.05, 11.1, 9.2
PAD = 20
LAYOUTS = {
    'desktop': (62, True),
    'tablet': (62, False),
    'mobile': (50, False),
}
ACTIVITY_WEEKS = 40

# Normalized eye ellipses in tight-bust-crop space: (cx, cy, rx, ry)
EYE_ZONES = (
    (0.345, 0.382, 0.088, 0.044),  # viewer's left eye
    (0.640, 0.435, 0.088, 0.044),  # viewer's right eye
)


# ---------------------------------------------------------------- portrait builder

def _hex_rgb(h):
    h = h.lstrip('#')
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _luma(r, g, b):
    return 0.299 * r + 0.587 * g + 0.114 * b


def _dist(c1, c2):
    return ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2) ** 0.5


def _smoothstep(a, b, x):
    t = max(0.0, min(1.0, (x - a) / max(1e-6, b - a)))
    return t * t * (3.0 - 2.0 * t)


def _extract_subject_mask(im_rgb):
    """Remove pure-white cutout background or smooth wall background from borders."""
    w, h = im_rgb.size
    px = im_rgb.load()

    corners = [px[0, 0], px[w - 1, 0], px[2, 2], px[w - 3, 2]]
    is_white_bg = all(_luma(*c) >= 230 and (max(c) - min(c)) <= 24 for c in corners)

    bg = [[False] * w for _ in range(h)]
    q = deque()
    seeds = [(x, 0) for x in range(w)]
    for y in range(int(h * 0.88)):
        seeds.append((0, y))
        seeds.append((w - 1, y))

    if is_white_bg:
        for x, y in seeds:
            c = px[x, y]
            if not bg[y][x] and _luma(*c) >= 210 and (max(c) - min(c)) <= 32:
                bg[y][x] = True
                q.append((x, y))
        while q:
            cx, cy = q.popleft()
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                if 0 <= nx < w and 0 <= ny < h and not bg[ny][nx]:
                    c = px[nx, ny]
                    if _luma(*c) >= 200 and (max(c) - min(c)) <= 36:
                        bg[ny][nx] = True
                        q.append((nx, ny))
    else:
        for x, y in seeds:
            if not bg[y][x] and _luma(*px[x, y]) >= 88:
                bg[y][x] = True
                q.append((x, y))
        while q:
            cx, cy = q.popleft()
            cur = px[cx, cy]
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                if 0 <= nx < w and 0 <= ny < h and not bg[ny][nx]:
                    nxt = px[nx, ny]
                    if _luma(*nxt) >= 84 and _dist(cur, nxt) <= 22.0:
                        bg[ny][nx] = True
                        q.append((nx, ny))

    return [[not bg[y][x] for x in range(w)] for y in range(h)]


def _defringe_and_bleed(rgb_work, mask_img):
    """Eliminate white-matte hair halos and bleed pure interior colors outward before resize."""
    from PIL import ImageFilter

    w, h = rgb_work.size
    clean_mask = mask_img.filter(ImageFilter.MinFilter(3))
    core_mask = clean_mask.filter(ImageFilter.MinFilter(5))

    cpx = clean_mask.load()
    kpx = core_mask.load()
    out_rgb = rgb_work.copy()
    rpx = out_rgb.load()

    visited = [[-1] * w for _ in range(h)]
    src_col = [[None] * w for _ in range(h)]
    q = deque()
    for y in range(h):
        for x in range(w):
            if kpx[x, y] > 128:
                visited[y][x] = 0
                src_col[y][x] = rpx[x, y]
                q.append((x, y))

    while q:
        cx, cy = q.popleft()
        d = visited[cy][cx]
        if d >= 16:
            continue
        col = src_col[cy][cx]
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h and visited[ny][nx] == -1:
                visited[ny][nx] = d + 1
                src_col[ny][nx] = col
                q.append((nx, ny))

    for y in range(h):
        for x in range(w):
            col = src_col[y][x]
            if col is None:
                continue
            if cpx[x, y] <= 128:
                rpx[x, y] = col
            elif kpx[x, y] <= 128:
                if _luma(*rpx[x, y]) > _luma(*col) + 6:
                    rpx[x, y] = col

    soft_mask = clean_mask.filter(ImageFilter.GaussianBlur(radius=0.85))
    return out_rgb, clean_mask, soft_mask


def _tight_bust_crop(rgb_work, hard_mask, soft_mask):
    """Center tightly on head + collar so eyes and facial features get maximum resolution."""
    w, h = rgb_work.size
    bbox = hard_mask.getbbox()
    if not bbox:
        return rgb_work, soft_mask
    x0, y0, x1, y1 = bbox
    bh = max(1, y1 - y0)

    head_band = hard_mask.crop((x0, y0, x1, min(h, y0 + int(bh * 0.46))))
    hbbox = head_band.getbbox()
    if hbbox:
        hx0, _, hx1, _ = hbbox
        hx0 += x0
        hx1 += x0
    else:
        hx0, hx1 = x0, x1

    hcx = (hx0 + hx1) / 2.0
    hw = max(1, hx1 - hx0)

    crop_w = min(w, int(round(max(hw * 1.50, (x1 - x0) * 0.62))))
    crop_h = min(h, int(round(crop_w * 1.06)))

    cx0 = int(round(hcx - crop_w / 2.0))
    cx0 = max(0, min(w - crop_w, cx0))
    cy0 = max(0, min(h - crop_h, int(round(y0 - crop_h * 0.04))))
    box = (cx0, cy0, cx0 + crop_w, cy0 + crop_h)
    return rgb_work.crop(box), soft_mask.crop(box)


def _face_weight(x, y, cols, rows):
    """Smooth weight: 1.0 inside eyes/nose/mouth oval, 0.0 on outer hair and shirt."""
    nx = (x / max(1, cols - 1) - 0.50) / 0.25
    ny = (y / max(1, rows - 1) - 0.45) / 0.25
    d2 = nx * nx + ny * ny
    if d2 <= 0.64:
        return 1.0
    if d2 >= 1.44:
        return 0.0
    return (1.44 - d2) / 0.80


def _eye_weight(u, v):
    """Smooth elliptical weight (0..1) for the two eye zones in normalized [0..1] coords."""
    best = 0.0
    for cx, cy, rx, ry in EYE_ZONES:
        d2 = ((u - cx) / rx) ** 2 + ((v - cy) / ry) ** 2
        if d2 < 1.35:
            w = 1.0 - _smoothstep(0.50, 1.35, d2)
            if w > best:
                best = w
    return best


def _find_eye_catchlights(rgb_crop, cols, rows):
    """Locate genuine iris catchlights on high-res source so downsampling doesn't average them away."""
    cw, ch = rgb_crop.size
    px = rgb_crop.load()
    found = []

    for cx_n, cy_n, rx_n, ry_n in EYE_ZONES:
        # Step 1: locate dark iris centroid inside the inner core of each eye
        x0 = max(0, int((cx_n - rx_n * 0.68) * cw))
        x1 = min(cw - 1, int((cx_n + rx_n * 0.68) * cw))
        y0 = max(0, int((cy_n - ry_n * 0.62) * ch))
        y1 = min(ch - 1, int((cy_n + ry_n * 0.62) * ch))

        dark_pts = []
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                lum = _luma(*px[x, y])
                if lum < 72:
                    dark_pts.append((x, y, 72 - lum))
        if not dark_pts:
            continue

        w_sum = sum(w for _, _, w in dark_pts)
        ix = sum(x * w for x, _, w in dark_pts) / w_sum
        iy = sum(y * w for _, y, w in dark_pts) / w_sum

        # Step 2: find brightest specular peak inside the iris radius
        rad_x = max(2, int(rx_n * 0.42 * cw))
        rad_y = max(2, int(ry_n * 0.48 * ch))
        best_lum, best_xy = -1.0, None
        for y in range(max(0, int(iy) - rad_y), min(ch, int(iy) + rad_y + 1)):
            for x in range(max(0, int(ix) - rad_x), min(cw, int(ix) + rad_x + 1)):
                r, g, b = px[x, y]
                lum = _luma(r, g, b)
                # Genuine catchlight is bright and neutral (not warm skin)
                if lum > best_lum and (r - b) < 38:
                    best_lum = lum
                    best_xy = (x, y)

        if best_xy and best_lum >= 115:
            gx = min(cols - 1, max(0, int(round(best_xy[0] / max(1, cw - 1) * (cols - 1)))))
            gy = min(rows - 1, max(0, int(round(best_xy[1] / max(1, ch - 1) * (rows - 1)))))
            found.append((gx, gy, min(1.0, (best_lum - 105.0) / 110.0)))
    return found


def _build_blocks_mode(rgb_crop, mask_crop, mode):
    """Seamless 124x132 defringed matrix with dedicated 28-color eye palette + catchlight rescue."""
    from PIL import Image, ImageFilter

    cols, rows = 124, 132
    pitch = 2.55

    # Detect true catchlights BEFORE downsampling
    catchlights = _find_eye_catchlights(rgb_crop, cols, rows)

    # Dual-strength luminance-only sharpening: gentle on skin, crisper strictly inside eye zones
    y_ch, cb_ch, cr_ch = rgb_crop.convert('YCbCr').split()
    y_soft = y_ch.filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=5))
    y_eye = y_ch.filter(ImageFilter.UnsharpMask(radius=1.0, percent=135, threshold=2))

    cw, ch = rgb_crop.size
    y_mix = y_soft.copy()
    ys_px, ye_px, ym_px = y_soft.load(), y_eye.load(), y_mix.load()
    for y in range(ch):
        v = y / max(1, ch - 1)
        for x in range(cw):
            ew = _eye_weight(x / max(1, cw - 1), v)
            if ew > 0.0:
                ym_px[x, y] = int(round(ys_px[x, y] * (1.0 - ew) + ye_px[x, y] * ew))

    rgb_sharp = Image.merge('YCbCr', (y_mix, cb_ch, cr_ch)).convert('RGB')
    rgb = rgb_sharp.resize((cols, rows), Image.Resampling.LANCZOS)
    mask = mask_crop.resize((cols, rows), Image.Resampling.LANCZOS)

    rpx = rgb.load()
    mpx = mask.load()
    bg_hex = THEMES[mode]['bg']
    bg_rgb = _hex_rgb(bg_hex)
    sat = 0.76 if mode == 'dark' else 0.80

    comp = Image.new('RGB', (cols, rows), bg_rgb)
    cpx = comp.load()
    active = [[False] * cols for _ in range(rows)]
    eye_grid = [[0.0] * cols for _ in range(rows)]

    for y in range(rows):
        v_norm = y / max(1, rows - 1)
        fade_y = 1.0 - _smoothstep(rows * 0.80, rows - 1, y)
        lower_torso = _smoothstep(rows * 0.64, rows * 0.80, y)

        for x in range(cols):
            u_norm = x / max(1, cols - 1)
            side_l = _smoothstep(0, cols * 0.16, x)
            side_r = _smoothstep(0, cols * 0.12, cols - 1 - x)
            fade_x = 1.0 - lower_torso * (1.0 - min(side_l, side_r))

            alpha = (mpx[x, y] / 255.0) * fade_y * fade_x
            if alpha < 0.08:
                continue
            active[y][x] = True

            r, g, b = rpx[x, y]
            lum = _luma(r, g, b)
            warmth = r - b
            ew = _eye_weight(u_norm, v_norm)
            eye_grid[y][x] = ew

            mr = lum + (r - lum) * sat
            mg = lum + (g - lum) * sat
            mb = lum + (b - lum) * sat

            fw = _face_weight(x, y, cols, rows)
            if mode == 'dark':
                if fw > 0.0:
                    if lum < 95:
                        deepen = 1.0 - 0.10 * fw * (1.0 - lum / 95.0)
                        mr, mg, mb = mr * deepen, mg * deepen, mb * deepen
                    else:
                        # Slightly cleaner neutral-warm skin without muddy brown cast
                        mr, mg, mb = mr * 0.965, mg * 0.965, mb * 0.985
                outer = 1.0 - fw
                if outer > 0.0 and lum < 40:
                    lift = (40 - lum) * 0.30 * outer
                    mr += lift * 0.92
                    mg += lift * 0.96
                    mb += lift * 1.08

            # Surgical eye clarity refinement: clear sclera, deep crisp iris, never muddy
            if ew > 0.0:
                if lum < 92:
                    # Crisp iris & upper lash line without washing out
                    iris_k = 1.0 - 0.24 * ew * (1.0 - lum / 92.0)
                    mr, mg, mb = mr * iris_k, mg * iris_k, mb * iris_k
                elif lum >= 110 and warmth < 34:
                    # Clarify sclera (eye whites): neutralize yellow-brown haze & gently lift
                    sclera_k = ew * _smoothstep(34, 14, warmth) * _smoothstep(110, 155, lum)
                    target_lum = min(232.0, lum + 18.0 * sclera_k)
                    mr = mr * (1.0 - 0.55 * sclera_k) + target_lum * 0.55 * sclera_k
                    mg = mg * (1.0 - 0.55 * sclera_k) + target_lum * 0.55 * sclera_k
                    mb = mb * (1.0 - 0.58 * sclera_k) + min(238.0, target_lum + 4.0) * 0.58 * sclera_k

            rr = int(round(max(0.0, min(255.0, bg_rgb[0] + (mr - bg_rgb[0]) * alpha))))
            gg = int(round(max(0.0, min(255.0, bg_rgb[1] + (mg - bg_rgb[1]) * alpha))))
            bb = int(round(max(0.0, min(255.0, bg_rgb[2] + (mb - bg_rgb[2]) * alpha))))
            cpx[x, y] = (rr, gg, bb)

    # Reinforce true rescued catchlights (1 pixel per iris) so eyes stay alive & sharp
    hi_rgb = (234, 240, 246) if mode == 'dark' else (244, 248, 252)
    for gx, gy, strength in catchlights:
        if active[gy][gx]:
            cr, cg, cb = cpx[gx, gy]
            k = 0.45 + 0.35 * strength
            cpx[gx, gy] = (
                int(round(cr * (1.0 - k) + hi_rgb[0] * k)),
                int(round(cg * (1.0 - k) + hi_rgb[1] * k)),
                int(round(cb * (1.0 - k) + hi_rgb[2] * k)),
            )

    # Palette 1: 72 smooth MEDIANCUT colors for general face/hair/shirt
    quant_main = comp.quantize(colors=72, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert('RGB')
    qpx = quant_main.load()

    # Palette 2: 28 dedicated FASTOCTREE colors trained STRICTLY on the eye pixels
    # so eye sclera, iris depth, and catchlights never lose palette slots to skin/hair
    eye_coords = [(x, y) for y in range(rows) for x in range(cols) if active[y][x] and eye_grid[y][x] > 0.22]
    eye_map = {}
    if eye_coords:
        eye_strip = Image.new('RGB', (len(eye_coords), 1))
        epx = eye_strip.load()
        for i, (ex, ey) in enumerate(eye_coords):
            epx[i, 0] = cpx[ex, ey]
        eye_quant = eye_strip.quantize(colors=min(28, len(eye_coords)),
                                       method=Image.Quantize.FASTOCTREE,
                                       dither=Image.Dither.NONE).convert('RGB')
        eqpx = eye_quant.load()
        for i, coord in enumerate(eye_coords):
            eye_map[coord] = eqpx[i, 0]

    by_color = defaultdict(list)
    for y in range(rows):
        row_colors = []
        for x in range(cols):
            if not active[y][x]:
                row_colors.append(None)
                continue
            qr, qg, qb = eye_map.get((x, y), qpx[x, y])
            col = f'#{qr:02x}{qg:02x}{qb:02x}'
            row_colors.append(None if col == bg_hex else col)

        x = 0
        for col, grp in groupby(row_colors):
            run_len = sum(1 for _ in grp)
            if col:
                by_color[col].append((x * pitch, y * pitch, run_len * pitch))
            x += run_len

    ordered = sorted(by_color.items(), key=lambda kv: -sum(rw for _, _, rw in kv[1]))
    bleed = 0.22
    paths = []
    for color, spans in ordered:
        d = ' '.join(
            f'M{px_x:.1f} {px_y:.1f}h{rw + bleed:.1f}v{pitch + bleed:.1f}h-{rw + bleed:.1f}z'
            for px_x, px_y, rw in spans
        )
        paths.append([color, d])

    return {
        'style': 'blocks',
        'w': round(cols * pitch, 1),
        'h': round(rows * pitch, 1),
        'paths': paths,
    }


def _build_halftone_mode(rgb_crop, mask_crop, mode):
    """Monochrome industrial halftone dot matrix."""
    from PIL import Image, ImageEnhance, ImageOps

    cols, rows = 54, 58
    pitch = 5.8
    gray = ImageOps.autocontrast(rgb_crop.convert('L'), cutoff=1)
    gray = ImageEnhance.Contrast(gray).enhance(1.12)
    gray = gray.resize((cols, rows), Image.Resampling.LANCZOS)
    mask = mask_crop.resize((cols, rows), Image.Resampling.LANCZOS)

    gpx = gray.load()
    mpx = mask.load()
    palette = THEMES[mode]['ink']
    by_color = defaultdict(list)

    for y in range(rows):
        fade_y = 1.0 - _smoothstep(rows * 0.80, rows - 1, y)
        lower_torso = _smoothstep(rows * 0.64, rows * 0.80, y)
        for x in range(cols):
            side_l = _smoothstep(0, cols * 0.16, x)
            side_r = _smoothstep(0, cols * 0.12, cols - 1 - x)
            fade_x = 1.0 - lower_torso * (1.0 - min(side_l, side_r))
            alpha = (mpx[x, y] / 255.0) * fade_y * fade_x
            if alpha < 0.25:
                continue
            v = gpx[x, y] / 255.0
            val = v if mode == 'dark' else (1.0 - v)
            r = (0.70 + 1.95 * (val ** 0.85)) * (0.45 + 0.55 * alpha)
            tone_i = min(len(palette) - 1, int(val * len(palette)))
            if alpha < 0.65:
                tone_i = max(0, tone_i - 1)
            by_color[palette[tone_i]].append([round(x * pitch + pitch / 2, 1),
                                              round(y * pitch + pitch / 2, 1),
                                              round(r, 2)])

    return {
        'style': 'halftone',
        'w': round(cols * pitch, 1),
        'h': round(rows * pitch, 1),
        'groups': [[c, pts] for c, pts in by_color.items()],
    }


def _build_ascii_mode(rgb_crop, mask_crop, mode):
    """High-density neutral-graphite ASCII with facial tone stretching + edge preservation."""
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    cols, rows = 78, 46
    cell_w, cell_h, font_size = 4.2, 7.4, 7.5
    gray = ImageOps.autocontrast(rgb_crop.convert('L'), cutoff=1)
    gray = gray.filter(ImageFilter.UnsharpMask(radius=1.8, percent=85, threshold=5))
    gray = ImageEnhance.Contrast(gray).enhance(1.10)
    gray = gray.resize((cols, rows), Image.Resampling.LANCZOS)
    mask = mask_crop.resize((cols, rows), Image.Resampling.LANCZOS)

    gpx = gray.load()
    mpx = mask.load()

    edges = [[0.0] * cols for _ in range(rows)]
    for y in range(1, rows - 1):
        for x in range(1, cols - 1):
            gx = (-gpx[x - 1, y - 1] + gpx[x + 1, y - 1]
                  - 2 * gpx[x - 1, y] + 2 * gpx[x + 1, y]
                  - gpx[x - 1, y + 1] + gpx[x + 1, y + 1])
            gy = (-gpx[x - 1, y - 1] - 2 * gpx[x, y - 1] - gpx[x + 1, y - 1]
                  + gpx[x - 1, y + 1] + 2 * gpx[x, y + 1] + gpx[x + 1, y + 1])
            edges[y][x] = min(1.0, ((gx * gx + gy * gy) ** 0.5) / 520.0)

    ramp = " .'`^\",:;Il!i~+_-?1tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#M&8%B@"
    palette = THEMES[mode]['ink']
    out_rows = []

    for y in range(rows):
        fade_y = 1.0 - _smoothstep(rows * 0.82, rows - 1, y)
        lower_torso = _smoothstep(rows * 0.64, rows * 0.80, y)
        cells_data = []
        for x in range(cols):
            side_l = _smoothstep(0, cols * 0.16, x)
            side_r = _smoothstep(0, cols * 0.12, cols - 1 - x)
            fade_x = 1.0 - lower_torso * (1.0 - min(side_l, side_r))
            alpha = (mpx[x, y] / 255.0) * fade_y * fade_x
            if alpha < 0.30:
                cells_data.append((' ', ''))
                continue

            v = gpx[x, y] / 255.0
            if v < 0.28:
                stretched = (v / 0.28) * 0.22
            else:
                stretched = 0.22 + ((v - 0.28) / 0.72) ** 1.15 * 0.78
            stretched = max(0.03, stretched - edges[y][x] * 0.24) * alpha

            val = stretched if mode == 'dark' else (1.0 - stretched)
            ch_idx = 1 + int(min(0.999, max(0.0, val)) * (len(ramp) - 2))
            tone_i = min(len(palette) - 1, int(val * len(palette)))
            cells_data.append((ramp[ch_idx], palette[tone_i]))

        row_runs = []
        for color, grp in groupby(cells_data, key=lambda c: c[1]):
            row_runs.append([''.join(c[0] for c in grp), color])
        out_rows.append(row_runs)

    return {
        'style': 'ascii',
        'w': round(cols * cell_w, 1),
        'h': round(rows * cell_h, 1),
        'cols': cols,
        'cell_w': cell_w,
        'cell_h': cell_h,
        'font_size': font_size,
        'rows': out_rows,
    }


def ensure_shaded_portraits(login, source_override=None, rebuild=False, style='blocks'):
    """Build v6 portrait caches (dark + light) using the requested style."""
    dark_json = PORTRAITS / 'dwgx-v6-dark.json'
    light_json = PORTRAITS / 'dwgx-v6-light.json'
    if not rebuild and not source_override and dark_json.exists() and light_json.exists():
        return True

    try:
        from PIL import Image
    except ImportError:
        return False

    PORTRAITS.mkdir(parents=True, exist_ok=True)
    cutout_path = PORTRAITS / 'dwgx-cutout.png'
    if source_override:
        src = Path(source_override)
    elif cutout_path.exists():
        src = cutout_path
    else:
        src = PORTRAITS / 'dwgx-source.png'
        if not src.exists():
            url = f'https://github.com/{login}.png?size=460'
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'dwgx-profile-render'})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    src.write_bytes(resp.read())
            except (urllib.error.URLError, TimeoutError, OSError):
                return False

    im = Image.open(src)
    has_alpha = im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info)
    side = min(im.size)
    left = (im.width - side) // 2
    top = (im.height - side) // 2
    im = im.crop((left, top, left + side, top + side))

    work_n = 420
    use_alpha = False
    if has_alpha:
        rgba = im.convert('RGBA').resize((work_n, work_n), Image.Resampling.LANCZOS)
        alpha_ch = rgba.split()[3]
        if alpha_ch.getextrema()[0] < 200:
            use_alpha = True
            mask_img = alpha_ch.point(lambda a: 255 if a > 96 else 0)
            rgb_work = rgba.convert('RGB')

    if not use_alpha:
        rgb_work = im.convert('RGB').resize((work_n, work_n), Image.Resampling.LANCZOS)
        mask_grid = _extract_subject_mask(rgb_work)
        mask_img = Image.new('L', (work_n, work_n), 0)
        mp = mask_img.load()
        for y in range(work_n):
            for x in range(work_n):
                if mask_grid[y][x]:
                    mp[x, y] = 255

    rgb_clean, hard_mask, soft_mask = _defringe_and_bleed(rgb_work, mask_img)
    rgb_crop, mask_crop = _tight_bust_crop(rgb_clean, hard_mask, soft_mask)
    builders = {
        'blocks': _build_blocks_mode,
        'halftone': _build_halftone_mode,
        'ascii': _build_ascii_mode,
    }
    fn = builders.get(style, _build_blocks_mode)
    dark_json.write_text(json.dumps(fn(rgb_crop, mask_crop, 'dark'), separators=(',', ':')), encoding='utf-8')
    light_json.write_text(json.dumps(fn(rgb_crop, mask_crop, 'light'), separators=(',', ':')), encoding='utf-8')
    return True


# ---------------------------------------------------------------- data

def collect(*args):
    """Extra numbers only the card needs. Compatible with both 5-arg and 6-arg callers."""
    if len(args) == 6:
        _profile, login, token, graphql, source, followers = args
    elif len(args) == 5:
        login, token, graphql, source, followers = args
    else:
        raise TypeError(f'collect() expects 5 or 6 arguments, got {len(args)}')

    stats = {'followers': followers or None}
    if token:
        try:
            user = graphql(
                'query($login:String!){user(login:$login){createdAt repositoriesContributedTo('
                'contributionTypes:[COMMIT,PULL_REQUEST,REPOSITORY]){totalCount}}}',
                {'login': login}, token)['user']
            stats['contributed'] = user['repositoriesContributedTo']['totalCount']
            start = date.fromisoformat(user['createdAt'][:10])
            stats['since'] = start.year
            windows, now = [], datetime.now(timezone.utc).date()
            while start <= now:
                end = min(start + timedelta(days=364), now)
                windows.append(f'w{len(windows)}:contributionsCollection(from:"{start}T00:00:00Z",'
                               f'to:"{end}T23:59:59Z"){{contributionCalendar{{totalContributions}}}}')
                start = end + timedelta(days=1)
            years = graphql('query($login:String!){user(login:$login){' + ' '.join(windows) + '}}',
                            {'login': login}, token)['user']
            stats['contributions'] = sum(w['contributionCalendar']['totalContributions'] for w in years.values())
        except (urllib.error.URLError, RuntimeError, TimeoutError, KeyError, TypeError, ValueError):
            pass

    items = source or []
    pushed = [r for r in items if isinstance(r, dict) and not r.get('fork')
              and r.get('pushed_at') and str(r.get('name', '')).lower() != login.lower()]
    if pushed:
        newest = max(pushed, key=lambda r: r['pushed_at'])
        when = datetime.fromisoformat(newest['pushed_at'].replace('Z', '+00:00')).astimezone(JST)
        stats['last_push'] = f"{newest['name']} · {when:%m-%d %H:%M} JST"
    else:
        for ev in items:
            if not isinstance(ev, dict):
                continue
            name = (ev.get('repo') or {}).get('name', '').split('/')[-1]
            if ev.get('type') == 'PushEvent' and name and name.lower() != login.lower():
                when = datetime.fromisoformat(ev['created_at'].replace('Z', '+00:00')).astimezone(JST)
                stats['last_push'] = f'{name} · {when:%m-%d %H:%M} JST'
                break
    return stats


def uptime(born, today):
    start = date.fromisoformat(born)
    months = (today.year - start.year) * 12 + today.month - start.month - (today.day < start.day)
    year, month = divmod(start.month - 1 + months, 12)
    anchor_year = start.year + year
    next_first = date(anchor_year + (month == 11), (month + 1) % 12 + 1, 1)
    anchor = date(anchor_year, month + 1, min(start.day, (next_first - timedelta(days=1)).day))
    plural = lambda n, unit: f'{n} {unit}{"" if n == 1 else "s"}'
    return ', '.join((plural(months // 12, 'year'), plural(months % 12, 'month'), plural((today - anchor).days, 'day')))


def fill(value, profile, ctx):
    if '{uptime}' in value and profile.get('born'):
        value = value.replace('{uptime}', uptime(str(profile['born']), date.fromisoformat(ctx['today'])))
    value = value.replace('{days}', str(ctx['uptime']))
    return re.sub(r'\{stars:([^}]+)\}', lambda m: f"{ctx['stars_map'].get(m[1], 0):,}", value)


def weekly(calendar):
    weeks = (calendar or {}).get('weeks') or []
    return [sum(d['contributionCount'] for d in w['contributionDays']) for w in weeks][-ACTIVITY_WEEKS:]


def normalize_row(key, value):
    """Apply display refinements without requiring profile.toml edits."""
    if key == 'Agents' and value.strip().lower() == 'dwgx':
        return [('Agents', 'Claude Code · Codex · Gemini')]
    if key == 'Interests' and '東方' in value:
        return [('Interests', 'VRChat RE · Sound & Rhythm · Minecraft · VR')]
    if key == 'Languages.Code' and value.strip() == 'JS, TS, Go, Rust, C#, Python, C++, Java':
        return [
            ('Languages.Systems', 'Rust, C, C++, Go, x86-64 Asm, Vex'),
            ('Languages.App', 'TS, JS, Python, C#, Java, Lean 4'),
        ]
    return [(key, value)]


# ---------------------------------------------------------------- drawing

def px_width(s, size=SIZE):
    adv = size * 0.56
    return sum(size * 1.02 if east_asian_width(c) in 'WF' else adv for c in s)


def key_spans(key, theme, leading_dot=True):
    parts = [f'<tspan fill="{theme["dim"]}">. </tspan>'] if leading_dot else []
    for i, seg in enumerate(key.split('.')):
        if i:
            parts.append(f'<tspan fill="{theme["text"]}">.</tspan>')
        parts.append(f'<tspan fill="{theme["key"]}">{escape(seg)}</tspan>')
    parts.append(f'<tspan fill="{theme["text"]}">:</tspan>')
    raw = ('. ' if leading_dot else '') + key + ':'
    return ''.join(parts), px_width(raw)


def dotted_rule(x1, x2, y, theme):
    if x2 - x1 < 8:
        return ''
    return (f'<line x1="{x1:.1f}" y1="{y - 3.6:.1f}" x2="{x2:.1f}" y2="{y - 3.6:.1f}" '
            f'stroke="{theme["dim"]}" stroke-width="1.25" stroke-dasharray="1.3 5.0" stroke-linecap="round"/>')


def kv_svg(x, right, y, key, value, theme, val_color='value', leading_dot=True):
    k_html, k_px = key_spans(key, theme, leading_dot=leading_dot)
    v_px = px_width(value)
    if x + k_px + v_px + 14 <= right:
        leader = dotted_rule(x + k_px + 8, right - v_px - 8, y, theme)
        return [
            f'<text x="{x:g}" y="{y:g}">{k_html}</text>'
            f'{leader}'
            f'<text x="{right:.1f}" y="{y:g}" text-anchor="end" fill="{theme[val_color]}">{escape(value)}</text>'
        ]
    return [
        f'<text x="{x:g}" y="{y:g}">{k_html}</text>',
        f'<text x="{right:.1f}" y="{y + LINE:g}" text-anchor="end" fill="{theme[val_color]}">{escape(value)}</text>',
    ]


def stat_rows(x, right, y_start, ctx, theme, columns):
    card = ctx.get('card') or {}
    contributed = card.get('contributed')
    repos = f"{ctx['public_repos']:,}" + (f' (+{contributed} contributed)' if contributed else '')
    total = card.get('contributions')
    pairs = [
        (('Repos', repos), ('Stars', f"{ctx['total_stars']:,}")),
        (('Contributions', f"{total:,} since {card.get('since')}") if total else None,
         ('Followers', f"{card['followers']:,}") if card.get('followers') else None),
    ]
    rows, y = [], y_start
    split_x = x + (columns - 22) * ADVANCE
    for left, right_item in pairs:
        if left and right_item and columns >= 60:
            l_items = kv_svg(x, split_x - 8, y, left[0], left[1], theme, val_color='value_soft')
            r_items = kv_svg(split_x + 14, right, y, right_item[0], right_item[1], theme,
                             val_color='value_soft', leading_dot=False)
            sep = f'<text x="{split_x + 3:.1f}" y="{y:g}" text-anchor="middle" fill="{theme["dim"]}">|</text>'
            if len(l_items) == 1 and len(r_items) == 1:
                rows.append(l_items[0] + sep + r_items[0])
                y += LINE
                continue
        for item in filter(None, (left, right_item)):
            for chunk in kv_svg(x, right, y, item[0], item[1], theme, val_color='value_soft'):
                rows.append(chunk)
                y += LINE
    return rows, y


def info(profile, ctx, theme, x, top, columns):
    right = x + columns * ADVANCE
    parts, y = [], top + SIZE

    def add(*items):
        parts.append(f'<g>{"".join(items)}</g>')

    def heading(title, colour='text'):
        start = x + px_width(title) + 10
        add(f'<text x="{x:g}" y="{y:g}" font-weight="700" fill="{theme[colour]}">{escape(title)}</text>',
            f'<path d="M{start:.1f} {y - 4.2:g}H{right:.1f}" stroke="{theme["border"]}"/>')

    heading(profile['prompt'], 'prompt')
    y += LINE
    for section in profile['neofetch']['section']:
        title = section.get('title')
        if title:
            y += LINE * .55
            heading(title)
            y += LINE
        val_color = 'value_soft' if title == 'Contact' else 'value'
        for row in section['rows']:
            if not row:
                y += LINE * .5
                continue
            raw_val = fill(row[1], profile, ctx)
            for k, v in normalize_row(row[0], raw_val):
                for chunk in kv_svg(x, right, y, k, v, theme, val_color=val_color):
                    add(chunk)
                    y += LINE

    y += LINE * .55
    heading('GitHub')
    y += LINE
    s_rows, y = stat_rows(x, right, y, ctx, theme, columns)
    for chunk in s_rows:
        add(chunk)

    if counts := weekly(ctx.get('calendar')):
        label = f'{len(counts)} weeks'
        k_html, k_px = key_spans('Activity', theme)
        l_px = px_width(label)
        bar_area = min(215.0, max(120.0, right - x - k_px - l_px - 32))
        bar_end = right - l_px - 10
        bar_start = bar_end - bar_area
        step = bar_area / len(counts)
        peak = max(counts) or 1
        bars = []
        palette = theme['bars']
        for i, n in enumerate(counts):
            if n:
                ratio = (n / peak) ** 0.55
                h = 2.5 + 10.5 * ratio
                fill_c = palette[min(len(palette) - 1, int(ratio * len(palette)))]
            else:
                h = 2.0
                fill_c = theme['bar_empty']
            bars.append(f'<rect x="{bar_start + i * step:.1f}" y="{y + 1 - h:.1f}" '
                        f'width="{max(1.5, step - 1.5):.1f}" height="{h:.1f}" rx="1" fill="{fill_c}"/>')
        leader = dotted_rule(x + k_px + 8, bar_start - 8, y, theme)
        add(f'<text x="{x:g}" y="{y:g}">{k_html}</text>', leader, *bars,
            f'<text x="{right:.1f}" y="{y:g}" text-anchor="end" fill="{theme["value_soft"]}">{escape(label)}</text>')
        y += LINE

    if last := (ctx.get('card') or {}).get('last_push'):
        for chunk in kv_svg(x, right, y, 'Last.Push', last, theme, val_color='value_soft'):
            add(chunk)
            y += LINE

    y += LINE * .7
    closing = profile['neofetch'].get('closing', '')
    prompt_html = (
        f'<tspan fill="{theme["key"]}" font-weight="700">{escape(profile["prompt"])}</tspan>'
        f'<tspan fill="{theme["dim"]}">:</tspan>'
        f'<tspan fill="{theme["value_soft"]}">~</tspan>'
        f'<tspan fill="{theme["dim"]}">$ </tspan>'
        f'<tspan fill="{theme["text"]}">{escape(closing)}</tspan>'
    )
    prompt_px = px_width(f"{profile['prompt']}:~$ {closing}")
    add(f'<text x="{x:g}" y="{y:g}">{prompt_html}</text>',
        f'<rect class="c" x="{x + prompt_px + 6:.1f}" y="{y - 11.2:g}" width="7" height="14" rx="1" fill="{theme["key"]}"/>')
    return parts, y + 6 - top


def portrait(mode, theme, x, y):
    """Render cached v6 portrait (blocks / halftone / ascii); fallback to dwgx.txt."""
    v6_path = PORTRAITS / f'dwgx-v6-{mode}.json'
    if v6_path.exists():
        blob = json.loads(v6_path.read_text(encoding='utf-8'))
        style = blob.get('style')
        w, h = float(blob['w']), float(blob['h'])

        if style == 'blocks':
            parts = [f'<g aria-hidden="true" transform="translate({x:.1f} {y:.1f})">']
            for color, d in blob['paths']:
                parts.append(f'<path fill="{color}" d="{d}"/>')
            return [*parts, '</g>'], (w, h)

        if style == 'halftone':
            parts = [f'<g aria-hidden="true" transform="translate({x:.1f} {y:.1f})">']
            for color, pts in blob['groups']:
                circles = ''.join(f'<circle cx="{cx}" cy="{cy}" r="{r}"/>' for cx, cy, r in pts)
                parts.append(f'<g fill="{color}">{circles}</g>')
            return [*parts, '</g>'], (w, h)

        if style == 'ascii':
            cols = blob['cols']
            cw, ch, fs = blob['cell_w'], blob['cell_h'], blob['font_size']
            parts = [f'<g aria-hidden="true" font-size="{fs}">']
            for r_idx, runs in enumerate(blob['rows']):
                spans = []
                has_ink = False
                for seg, color in runs:
                    if color:
                        has_ink = True
                        spans.append(f'<tspan fill="{color}">{escape(seg)}</tspan>')
                    else:
                        spans.append(escape(seg))
                if has_ink:
                    parts.append(
                        f'<text x="{x:g}" y="{y + ch * (r_idx + 1):.1f}" '
                        f'textLength="{cols * cw:.1f}" lengthAdjust="spacingAndGlyphs" '
                        f'xml:space="preserve">{"".join(spans)}</text>'
                    )
            return [*parts, '</g>'], (w, h)

    art = (PORTRAITS / 'dwgx.txt').read_text(encoding='ascii').splitlines()
    parts = [f'<g aria-hidden="true" font-size="{FALLBACK_SIZE}" fill="{theme["ink"][3]}">']
    for row, chars in enumerate(art):
        if chars:
            parts.append(f'<text x="{x:g}" y="{y + FALLBACK_H * (row + .8):.2f}" '
                         f'textLength="{len(chars) * FALLBACK_W:.1f}" lengthAdjust="spacingAndGlyphs" '
                         f'xml:space="preserve">{escape(chars)}</text>')
    return [*parts, '</g>'], (FALLBACK_COLS * FALLBACK_W, len(art) * FALLBACK_H)


def render_svg(profile, ctx, mode, viewport):
    theme = THEMES[mode]
    columns, beside = LAYOUTS[viewport]
    text_w = columns * ADVANCE
    _, (art_w, art_h) = portrait(mode, theme, 0, 0)
    _, info_h = info(profile, ctx, theme, 0, 0, columns)
    if beside:
        gap = 30
        width = PAD + art_w + gap + text_w + PAD
        height = max(art_h, info_h) + PAD * 2
        art_at = (PAD, (height - art_h) / 2)
        info_at = (PAD + art_w + gap, (height - info_h) / 2)
    else:
        width = text_w + PAD * 2
        height = art_h + info_h + PAD * 3
        art_at = ((width - art_w) / 2, PAD)
        info_at = (PAD, art_h + PAD * 2)
    art, _ = portrait(mode, theme, *art_at)
    rows, _ = info(profile, ctx, theme, *info_at, columns)
    summary = 'Character portrait of dwgx. ' + ' '.join(
        f'{row[0]}: {fill(row[1], profile, ctx)}.'
        for section in profile['neofetch']['section'] for row in section['rows'] if row)
    return '\n'.join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-labelledby="title desc">',
        f'<title id="title">{escape(profile["prompt"])} — neofetch</title>',
        f'<desc id="desc">{escape(summary)}</desc>',
        '<style>text{white-space:pre}.c{animation:blink 1.1s steps(1) infinite}'
        '@keyframes blink{50%{opacity:0}}'
        '@media(prefers-reduced-motion:reduce){.c{animation:none}}</style>',
        f'<rect x=".5" y=".5" width="{width - 1:.0f}" height="{height - 1:.0f}" rx="10" fill="{theme["bg"]}" stroke="{theme["border"]}"/>',
        f'<g font-family="{MONO}" font-size="{SIZE}">',
        *art, *rows,
        '</g>', '</svg>', '',
    ])


def write_assets(profile, ctx, directory):
    ensure_shaded_portraits(str(profile.get('login') or 'dwgx'))
    for mode in THEMES:
        for viewport in LAYOUTS:
            name = f'profile-card-{viewport}-{mode}.svg'
            (directory / name).write_text(render_svg(profile, ctx, mode, viewport), encoding='utf-8')


def readme(profile):
    variants = []
    for width, viewport in ((543, 'mobile'), (1011, 'tablet')):
        src = f'{CARD_ASSETS}/profile-card-{viewport}'
        variants.append(f'  <source media="(max-width: {width}px) and (prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
        variants.append(f'  <source media="(max-width: {width}px)" srcset="{src}-light.svg" />')
    src = f'{CARD_ASSETS}/profile-card-desktop'
    variants.append(f'  <source media="(prefers-color-scheme: dark)" srcset="{src}-dark.svg" />')
    variants.append(f'  <img src="{src}-light.svg" width="100%" alt="dwgx: character portrait, setup, current projects, contact and GitHub statistics" />')
    links = ' · '.join(f'<a href="{escape(link["url"])}">{escape(link["label"])}</a>'
                       for link in profile['neofetch'].get('link', []))
    return '\n'.join(['<picture>', *variants, '</picture>', '', f'<p align="center"><sub>{links}</sub></p>', '', ''])


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Rebuild v6 portrait caches (blocks / halftone / ascii).')
    ap.add_argument('--login', default='dwgx')
    ap.add_argument('--source', default=None, help='Optional local avatar image path')
    ap.add_argument('--style', choices=('blocks', 'halftone', 'ascii'), default='blocks')
    args = ap.parse_args()
    ok = ensure_shaded_portraits(args.login, source_override=args.source, rebuild=True, style=args.style)
    print(f'rebuilt v6 portraits ({args.style})' if ok else 'failed to build portraits (check Pillow / network)')