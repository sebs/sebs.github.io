#!/usr/bin/env python3
"""Static contour drawings of the shader reel's topography, as SVG includes.

The hero's topography.glsl cuts a warped fBm height field into contour lines.
This script evaluates the same field (the same hash, value noise, fBm and
domain warp, at time 0) on a grid, traces its contours with marching squares
and writes them as inline-SVG Liquid includes, so the motif can appear where a
WebGL canvas would be too much:

  _includes/topo-mark.svg   nested rings around a summit — the wordmark's mark
  _includes/topo-band.svg   a low strip along the top of the footer
  _includes/topo-field.svg  the full-bleed field behind the 404 page

Lines carry classes, not colours (`topo__minor`, `topo__major`; every fifth
level is major, as in the shader), so both colour modes style them in CSS.
Standard library only; the output is deterministic, so rerunning it after a
change here is the only step:

    python3 scripts/generate_contours.py
"""

import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDES = ROOT / "_includes"

LEVELS = 26.0   # contour lines per unit of height, as `h * 26.` in the shader
MAJOR_EVERY = 5


# --- The shader's noise, line for line ----------------------------------------
def fract(x):
    return x - math.floor(x)


def hash12(x, y):
    p3 = [fract(x * 0.1031), fract(y * 0.1031), fract(x * 0.1031)]
    d = p3[0] * (p3[1] + 33.33) + p3[1] * (p3[2] + 33.33) + p3[2] * (p3[0] + 33.33)
    p3 = [c + d for c in p3]
    return fract((p3[0] + p3[1]) * p3[2])


def vnoise(x, y):
    ix, iy = math.floor(x), math.floor(y)
    fx, fy = x - ix, y - iy
    ux, uy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = hash12(ix, iy), hash12(ix + 1, iy)
    c, d = hash12(ix, iy + 1), hash12(ix + 1, iy + 1)
    return (a + (b - a) * ux) + ((c + (d - c) * ux) - (a + (b - a) * ux)) * uy


def fbm(x, y):
    s, a = 0.0, 0.5
    for _ in range(5):
        s += a * vnoise(x, y)
        # GLSL mat2(.8, .6, -.6, .8) is column-major: r * p = (.8x - .6y, .6x + .8y).
        x, y = (0.8 * x - 0.6 * y) * 2.02, (0.6 * x + 0.8 * y) * 2.02
        a *= 0.5
    return s


def height(px, py):
    """topography.glsl's height at time 0, before the pointer parallax."""
    qx, qy = px * 1.35, py * 1.35
    wx = fbm(qx + 1.7, qy + 9.2)
    wy = fbm(qx + 8.3, qy + 2.8)
    return fbm(qx + 1.1 * wx, qy + 1.1 * wy)


# --- Marching squares -----------------------------------------------------------
def contours(field, nx, ny, level):
    """Polylines where `field` (ny rows of nx values) crosses `level`."""
    def interp(ax, ay, av, bx, by, bv):
        t = (level - av) / (bv - av)
        return (ax + (bx - ax) * t, ay + (by - ay) * t)

    segments = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            v0, v1 = field[j][i], field[j][i + 1]
            v2, v3 = field[j + 1][i + 1], field[j + 1][i]
            idx = (v0 > level) | (v1 > level) << 1 | (v2 > level) << 2 | (v3 > level) << 3
            if idx in (0, 15):
                continue
            e = {
                0: lambda: interp(i, j, v0, i + 1, j, v1),
                1: lambda: interp(i + 1, j, v1, i + 1, j + 1, v2),
                2: lambda: interp(i, j + 1, v3, i + 1, j + 1, v2),
                3: lambda: interp(i, j, v0, i, j + 1, v3),
            }
            pairs = {
                1: [(0, 3)], 2: [(0, 1)], 3: [(1, 3)], 4: [(1, 2)], 6: [(0, 2)], 7: [(2, 3)],
                8: [(2, 3)], 9: [(0, 2)], 11: [(1, 2)], 12: [(1, 3)], 13: [(0, 1)], 14: [(0, 3)],
            }.get(idx)
            if pairs is None:  # saddles 5 and 10: resolve by the cell's centre
                centre = (v0 + v1 + v2 + v3) / 4 > level
                pairs = {5: [(0, 1), (2, 3)] if not centre else [(0, 3), (1, 2)],
                         10: [(0, 3), (1, 2)] if not centre else [(0, 1), (2, 3)]}[idx]
            for a, b in pairs:
                segments.append((e[a](), e[b]()))
    return stitch(segments)


def stitch(segments):
    key = lambda p: (round(p[0], 6), round(p[1], 6))
    ends = {}
    for s in segments:
        for end in (0, 1):
            ends.setdefault(key(s[end]), []).append(s)
    used, lines = set(), []
    for s in segments:
        if id(s) in used:
            continue
        used.add(id(s))
        line = [s[0], s[1]]
        for forward in (True, False):
            while True:
                tip = line[-1] if forward else line[0]
                nxt = next((t for t in ends.get(key(tip), []) if id(t) not in used), None)
                if nxt is None:
                    break
                used.add(id(nxt))
                other = nxt[1] if key(nxt[0]) == key(tip) else nxt[0]
                if forward:
                    line.append(other)
                else:
                    line.insert(0, other)
        lines.append(line)
    return lines


def simplify(points, eps):
    """Douglas-Peucker, iterative."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy) or 1e-9
        best, best_i = 0.0, None
        for i in range(a + 1, b):
            px, py = points[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > best:
                best, best_i = d, i
        if best_i is not None and best > eps:
            keep[best_i] = True
            stack += [(a, best_i), (best_i, b)]
    return [p for p, k in zip(points, keep) if k]


# --- Drawings --------------------------------------------------------------------
def sample(x0, y0, x1, y1, nx, ny):
    return [[height(x0 + (x1 - x0) * i / (nx - 1), y0 + (y1 - y0) * j / (ny - 1))
             for i in range(nx)] for j in range(ny)]


def chaikin(points, closed, rounds=2):
    """Corner cutting, so grid-traced lines read as the shader's smooth ones."""
    for _ in range(rounds):
        if len(points) < 3:
            return points
        src = points + [points[0]] if closed else points
        out = [] if closed else [points[0]]
        for (ax, ay), (bx, by) in zip(src, src[1:]):
            out += [(0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by), (0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by)]
        points = out if closed else out + [points[-1]]
    return points


def paths(field, nx, ny, width, height_px, eps, min_len, levels=None):
    lo = min(min(r) for r in field) * LEVELS
    hi = max(max(r) for r in field) * LEVELS
    sx, sy = width / (nx - 1), height_px / (ny - 1)
    out = {"minor": [], "major": []}
    for n in levels if levels is not None else range(math.ceil(lo), math.floor(hi) + 1):
        kind = "major" if n % MAJOR_EVERY == 0 else "minor"
        for line in contours(field, nx, ny, n / LEVELS):
            pts = [(x * sx, y * sy) for x, y in line]
            closed = len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-6
            if closed:
                pts = pts[:-1]
            pts = simplify(chaikin(pts, closed), eps)
            if closed:
                pts = pts + [pts[0]]
            if len(pts) < 2 or sum(math.dist(p, q) for p, q in zip(pts, pts[1:])) < min_len:
                continue
            d = "M" + " ".join(f"{x:.1f} {y:.1f}" for x, y in (pts[:-1] if closed else pts))
            out[kind].append(d + ("Z" if closed else ""))
    return out


def svg(name, view_w, view_h, groups, comment, extra=""):
    body = "".join(
        f'<path class="topo__{kind}" d="{" ".join(ds)}"/>' for kind, ds in groups.items() if ds
    )
    text = (
        "{%- comment -%}\n  " + comment + "\n  Generated by scripts/generate_contours.py; do not edit by hand.\n{%- endcomment -%}\n"
        f'<svg class="topo topo--{name}{{% if include.class %}} {{{{ include.class }}}}{{% endif %}}" '
        f'viewBox="0 0 {view_w} {view_h}" {extra}xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">'
        f"{body}</svg>\n"
    )
    (INCLUDES / f"topo-{name}.svg").write_text(text)
    print(f"_includes/topo-{name}.svg  {len(text) / 1024:.1f} KB")


def area(pts):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))) / 2


def hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def mark_rings(n=56, rings=3):
    """Closed rings around a summit, as path data filling a 24-unit square.

    Candidates are local maxima of the field, each framed in windows of a few
    sizes. Ring levels sit evenly between the highest value on the window's
    border and the peak, so every ring closes inside the window. The winner is
    the summit whose outer ring is roundest and most convex (it has to read at
    20px), and its rings are scaled to fill the square with a 2-unit margin.
    """
    g = 90
    coarse = sample(-1.2, -1.2, 1.2, 1.2, g, g)
    best = None
    for j in range(1, g - 1):
        for i in range(1, g - 1):
            v = coarse[j][i]
            if any(coarse[j + dj][i + di] >= v for dj in (-1, 0, 1) for di in (-1, 0, 1) if di or dj):
                continue
            cx, cy = -1.2 + 2.4 * i / (g - 1), -1.2 + 2.4 * j / (g - 1)
            for r in (0.1, 0.16, 0.24):
                candidate = summit_rings(sample(cx - r, cy - r, cx + r, cy + r, n, n), n, rings)
                if candidate and (best is None or candidate[0] > best[0]):
                    best = candidate
    _, lines, (x0, y0, w, h) = best
    scale = 20 / max(w, h)
    ox, oy = 12 - w * scale / 2, 12 - h * scale / 2
    out = []
    for line in lines:
        pts = [(ox + (x - x0) * scale, oy + (y - y0) * scale) for x, y in line]
        pts = simplify(chaikin(pts, True), 0.04)
        out.append("M" + " ".join(f"{x:.2f} {y:.2f}" for x, y in pts) + "Z")
    return out


def summit_rings(field, n, rings):
    """(score, rings outermost first, outer bbox) for one window, or None."""
    peak = max(max(row) for row in field)
    rim = max(max(field[0]), max(field[-1]), max(row[0] for row in field), max(row[-1] for row in field))
    if peak <= rim:
        return None
    step = (peak - rim) / (rings + 0.6)
    lines = []
    for k in range(rings):
        found = [ln for ln in contours(field, n, n, rim + step * (0.6 + k))
                 if len(ln) > 3 and math.dist(ln[0], ln[-1]) < 1e-6]
        if len(found) != 1:  # one ring per level, or the mark splits
            return None
        lines.append(found[0][:-1])
    xs = [x for x, _ in lines[0]]
    ys = [y for _, y in lines[0]]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    convex = area(lines[0]) / (area(hull(lines[0])) or 1)
    score = (min(w, h) / max(w, h)) ** 2 * convex ** 4
    return score, lines, (min(xs), min(ys), w, h)


def main():
    # The mark: the four contour levels just below a summit, framed on it, so
    # the rings close inside the square.
    rings = mark_rings()  # outermost first
    # The summit ring is the major line, in accent; the rings around it are grey.
    svg("mark", 24, 24, {"minor": rings[:-1], "major": rings[-1:]},
        "Contour mark: closed rings around a summit of the topography field.")

    # The footer band: a wide, low strip.
    nx, ny = 400, 32
    band = paths(sample(-1.4, -0.105, 1.4, 0.105, nx, ny), nx, ny, 1600, 120, 0.6, 30)
    svg("band", 1600, 120, band, "Footer band: a strip of the topography field.",
        extra='preserveAspectRatio="xMidYMid slice" ')

    # The 404 field: the whole map.
    nx, ny = 320, 180
    field = paths(sample(-1.6, -0.9, 1.6, 0.9, nx, ny), nx, ny, 1600, 900, 0.9, 40)
    svg("field", 1600, 900, field, "404 backdrop: the full topography field.",
        extra='preserveAspectRatio="xMidYMid slice" ')


if __name__ == "__main__":
    main()
