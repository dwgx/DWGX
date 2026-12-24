"""Turn the owner's photo into the card's ASCII portrait. Run by hand, not by the workflow.

    python scripts/make_portrait.py path/to/photo.jpg

Needs opencv-python, numpy and pillow. The photo itself is never committed.
Drawn like a line drawing, one ink colour: lit skin stays blank, the face follows its real
contours, hair follows the direction of the strands, and the shoulders thin out. Shading
the face with greys made it look like a corpse on a dark card.
The crop, the cut-out seeds and the eye positions below belong to this one photo.
"""
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "profile_portraits" / "dwgx.txt"
COLS, ROWS = 66, 46
CW, CH = 12, 24                 # working pixels per character cell
CROP = (728, 270, 1703, 1768)   # x0, y0, x1, y1 in photo pixels
EYES = ((16, 19), (18, 38))     # row, column of each upper lid
LID, IRIS = "_,@@@@._", ' `"@@"\' '
FACE_GLYPHS = " .,'`-_~^\"=+*:;!|/\\()[]<>{}irjcvxzonuaeqpdbhkgwmMHNWUVYTLJ70O@%#&8$"


def cut_out(photo):
    """GrabCut the person off the plain wall. Seeds are in 1024px photo coordinates."""
    img = cv2.resize(photo, (1024, 1024), interpolation=cv2.INTER_AREA)
    m = np.full(img.shape[:2], cv2.GC_PR_BGD, np.uint8)
    body = [[560, 165], [690, 165], [775, 300], [790, 520], [740, 690], [640, 720], [800, 820],
            [900, 900], [950, 1023], [150, 1023], [250, 720], [420, 640], [370, 560],
            [380, 380], [450, 220]]
    cv2.fillPoly(m, [np.array(body)], cv2.GC_PR_FGD)
    cv2.ellipse(m, (560, 450), (120, 165), 0, 0, 360, cv2.GC_FGD, -1)
    cv2.rectangle(m, (330, 820), (760, 1023), cv2.GC_FGD, -1)
    cv2.rectangle(m, (520, 210), (660, 260), cv2.GC_FGD, -1)
    for x0, y0, x1, y1 in [(0, 0, 1023, 130), (0, 0, 300, 640), (850, 0, 1023, 700), (0, 0, 130, 1023)]:
        cv2.rectangle(m, (x0, y0), (x1, y1), cv2.GC_BGD, -1)
    bg, fg = np.zeros((1, 65)), np.zeros((1, 65))
    cv2.grabCut(img, m, None, bg, fg, 8, cv2.GC_INIT_WITH_MASK)
    a = np.where((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    _, lab, st, _ = cv2.connectedComponentsWithStats(a)
    a = np.where(lab == 1 + st[1:, cv2.CC_STAT_AREA].argmax(), 255, 0).astype(np.uint8)
    a = cv2.morphologyEx(a, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    a = cv2.resize(a, photo.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    return cv2.erode(a, np.ones((11, 11), np.uint8))  # drop the fringe of wall


def cells(a):
    return cv2.resize(a.astype(np.float32), (COLS, ROWS), interpolation=cv2.INTER_AREA)


def zones(f, alpha):
    """Split the person into hair and shirt (dark) and everything else (lit)."""
    depth = np.linspace(0, 1, f.shape[0], dtype=np.float32)[:, None] * np.ones((1, f.shape[1]), np.float32)
    dark = (cv2.GaussianBlur(f, (0, 0), CW * .8) < .22).astype(np.float32) * alpha
    return depth, dark, dark * (depth < .77), dark * (depth >= .77)


def body(f, alpha):
    """Outline, hair and shirt: one character per cell, by which part the cell belongs to."""
    depth, _, hair, shirt = zones(f, alpha)
    skin = alpha * (1 - np.clip(hair + shirt, 0, 1))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(f.shape[1] * .075) | 1,) * 2)
    pits = cv2.morphologyEx(cv2.GaussianBlur(f, (0, 0), 2), cv2.MORPH_BLACKHAT, kernel)
    feature = (pits > .11).astype(np.float32) * cv2.erode(skin, np.ones((CW, CW), np.uint8))
    feature = cv2.dilate(feature, np.ones((3, 3), np.uint8))

    highlight = np.clip(f - cv2.GaussianBlur(f, (0, 0), CW * 1.1), 0, 1)
    soft = cv2.GaussianBlur(f, (0, 0), 2)
    gx, gy = cv2.Sobel(soft, cv2.CV_32F, 1, 0), cv2.Sobel(soft, cv2.CV_32F, 0, 1)
    cover, hair, shirt, feature, highlight, light = map(cells, (alpha, hair, shirt, feature, highlight, f))
    xx, yy, xy = cells(gx * gx), cells(gy * gy), cells(gx * gy)
    angle = (np.degrees(.5 * np.arctan2(2 * xy, xx - yy)) + 90) % 180  # along the strand

    rng = np.random.default_rng(3)
    pick = lambda chars: chars[rng.integers(len(chars))]
    stroke = lambda a: "_-" if a < 22 or a >= 158 else "\\" if a < 68 else "|!" if a < 112 else "/"
    inside = cover > .5

    def glyph(r, c):
        if not inside[r, c]:
            return " "
        low = r > ROWS * .76
        reach = np.hypot((c / (COLS - 1) - .5) / .50, max(r / (ROWS - 1) - .74, 0) / .30) if low else 0
        if reach > 1.12:                          # shoulders end in an oval, not at the frame
            return " "
        if reach > .92 and shirt[r, c] > .3:
            return pick(".,'`  ")
        if feature[r, c] > .34:
            return pick("@@@HMmg%")
        if feature[r, c] > .17:
            return pick("mpwgq%")
        if feature[r, c] > .07:
            return pick("'\"^~;:")
        edge = any(0 <= i < ROWS and 0 <= j < COLS and not inside[i, j]
                   for i, j in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)))
        if edge and not low:
            top = r == 0 or not inside[r - 1, c]
            return pick(",gwp%M@") if top else pick("j]|[{}%")
        if shirt[r, c] > .5:
            return pick("%%kkbH@j") if highlight[r, c] < .015 else pick("jli|!;")
        if hair[r, c] > .5:
            if highlight[r, c] > .045:
                return pick("  '`.")
            if highlight[r, c] > .018:
                return pick(stroke(angle[r, c]))
            return pick("jj%k|/") if light[r, c] < .09 else pick("j|{}!;")
        if edge:
            return pick("j]|[;:")
        if light[r, c] < .36:                     # lit skin stays empty, real shadow marks it
            return pick(";:!")
        return pick(".'`") if light[r, c] < .44 else " "

    return [[glyph(r, c) for c in range(COLS)] for r in range(ROWS)]


def glyph_bank():
    """Each face glyph as a small blurred bitmap, to match against the line drawing."""
    for name in ("consolab.ttf", "DejaVuSansMono-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, 22)
            break
        except OSError:
            continue
    else:
        sys.exit("no monospace bold font found")
    bank = []
    for char in FACE_GLYPHS:
        im = Image.new("L", (CW, CH), 0)
        ImageDraw.Draw(im).text((0, 1), char, font=font, fill=255)
        bank.append(cv2.GaussianBlur(np.asarray(im, np.float32) / 255, (0, 0), 1.6))
    return np.stack(bank)


def contours(gray, f, alpha):
    """Line drawing of the face: brows, eyes, nose, mouth, chin."""
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(f.shape[1] * .06) | 1,) * 2)
    pits = cv2.morphologyEx(cv2.GaussianBlur(f, (0, 0), 1.5), cv2.MORPH_BLACKHAT, kernel)
    small_dark = np.clip((pits - .09) / .07, 0, 1)
    dog = cv2.GaussianBlur(f, (0, 0), 3) - .985 * cv2.GaussianBlur(f, (0, 0), 4.8)
    edges = np.clip(-dog * 22, 0, 1)
    edges[edges < .25] = 0
    very_dark = np.clip((.30 - cv2.GaussianBlur(f, (0, 0), 2)) / .10, 0, 1)
    smooth = cv2.bilateralFilter(cv2.bilateralFilter(gray, 11, 40, 11), 11, 40, 11)
    faint = cv2.Canny(smooth, 18, 46).astype(np.float32) / 255       # chin, nose side, ear
    lower = (np.linspace(0, 1, f.shape[0])[:, None] > .50).astype(np.float32)
    jaw = cv2.dilate(faint, np.ones((3, 3), np.uint8)) * lower * .7
    ink = np.maximum.reduce([small_dark, edges, very_dark, jaw.astype(np.float32)])
    return cv2.dilate(ink, np.ones((2, 2), np.uint8)) * alpha


def draw(gray, alpha):
    f = gray.astype(np.float32) / 255
    rows = body(f, alpha)

    depth, dark, _, _ = zones(f, alpha)
    face = cv2.erode(alpha * (1 - dark), np.ones((CW, CW), np.uint8)) * (depth < .80)
    bank = glyph_bank()
    means = bank.mean((1, 2))
    target = cv2.GaussianBlur(contours(gray, f, alpha) * face, (0, 0), 1.6)
    target *= min(1.0, np.percentile(means, 99) * 2.2)
    cover = cells(face)
    for r in range(ROWS):
        for c in range(COLS):
            if cover[r, c] < .75:
                continue
            patch = target[r * CH:(r + 1) * CH, c * CW:(c + 1) * CW]
            if patch.mean() < .055:
                rows[r][c] = " "
                continue
            error = ((bank - patch) ** 2).mean((1, 2)) + .6 * (means - patch.mean()) ** 2
            rows[r][c] = FACE_GLYPHS[int(error.argmin())]

    for r, c in EYES:                             # too small to trace, so drawn by hand
        for line, text in ((rows[r], LID), (rows[r + 1], IRIS)):
            line[c - 1:c + 9] = [" ", *text, " "]
    return ["".join(row).rstrip() for row in rows]


def main(path):
    photo = cv2.imread(path)
    if photo is None:
        sys.exit(f"cannot read {path}")
    mask = cut_out(photo)
    x0, y0, x1, y1 = CROP
    size = (COLS * CW, ROWS * CH)
    gray = cv2.resize(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY)[y0:y1, x0:x1], size, interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(mask[y0:y1, x0:x1], size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    OUT.parent.mkdir(exist_ok=True)
    rows = draw(cv2.bilateralFilter(gray, 9, 35, 9), alpha)
    OUT.write_text("\n".join(rows) + "\n", encoding="ascii", newline="\n")
    print("wrote", OUT.name, f"{max(map(len, rows))}x{len(rows)}")


if __name__ == "__main__":
    main(sys.argv[1])
