"""Layout of a scanned page: the things OCR text alone does not tell you.

- ruled tables (from the printed lines), so they can be rebuilt as real tables
- bold text (from how thick the strokes are compared with the rest of the page)
- alignment of every block (left / centre / right / justified), from where the lines sit
- side-by-side columns (e.g. the two-column letterhead of Vietnamese official letters)
- coloured ink regions (red stamps, blue signatures), copied as images

Pure numpy, no extra libraries. All boxes here are in image pixels unless named *_pt."""
from collections import defaultdict


# ------------------------------------------------------------ helpers

def black_mask(gray):
    """Boolean ink mask of a cleaned grey/BW image (Otsu threshold)."""
    import numpy as np
    a = np.asarray(gray)
    hist = np.bincount(a.ravel(), minlength=256).astype(float)
    p = hist / hist.sum()
    om, mu = np.cumsum(p), np.cumsum(p * np.arange(256))
    t = int(np.argmax((mu[-1] * om - mu) ** 2 / (om * (1 - om) + 1e-9)))
    return a <= t


def _runs_mask(mask, length, axis):
    """True where a straight run of ink at least `length` long passes (horizontal axis=1, vertical axis=0)."""
    import numpy as np
    m = mask if axis == 1 else mask.T
    H, W = m.shape
    if W < length:
        return np.zeros_like(mask)
    c = np.pad(np.cumsum(m, axis=1, dtype=np.int32), ((0, 0), (1, 0)))
    full = ((c[:, length:] - c[:, :-length]) == length).astype(np.int32)   # window starting at s is all ink
    cf = np.pad(np.cumsum(full, axis=1), ((0, 0), (1, 0)))                 # cf[:, k] = sum(full[:, :k])
    x = np.arange(W)
    hi = np.minimum(x, full.shape[1] - 1) + 1
    lo = np.clip(x - length + 1, 0, full.shape[1])
    out = (cf[:, hi] - cf[:, lo]) > 0                                       # some full window covers x
    return out if axis == 1 else out.T


def _segments_1d(flags):
    """[(start, end)] of consecutive True values (end exclusive)."""
    import numpy as np
    f = np.concatenate([[False], flags, [False]]).astype(np.int8)
    d = np.diff(f)
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def is_bw(a):
    import numpy as np
    return float(((a < 40) | (a > 215)).mean()) > 0.97


def colored_mask(rgb):
    import numpy as np
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    return ((r - np.maximum(g, b) > 60) & (r > 120)) | ((b - np.maximum(r, g) > 50) & (b > 90))


# ------------------------------------------------------------ tables

def detect_tables(mask, dpi):
    """Ruled tables: returns [{bbox, rows:[y..], cols:[x..]}] in pixels, and a mask of the ruling lines."""
    import numpy as np
    H, W = mask.shape
    hmask = _runs_mask(mask, max(30, int(dpi * 0.5)), axis=1)
    vmask = _runs_mask(mask, max(20, int(dpi * 0.2)), axis=0)

    hlines = []                                    # (y, x0, x1)
    for y0, y1 in _segments_1d(hmask.any(axis=1)):
        band = hmask[y0:y1].any(axis=0)
        for x0, x1 in _segments_1d(band):
            if x1 - x0 >= dpi * 0.5:
                hlines.append(((y0 + y1) / 2, x0, x1))
    vlines = []                                    # (x, y0, y1)
    for x0, x1 in _segments_1d(vmask.any(axis=0)):
        band = vmask[:, x0:x1].any(axis=1)
        for y0, y1 in _segments_1d(band):
            if y1 - y0 >= dpi * 0.2:
                vlines.append(((x0 + x1) / 2, y0, y1))

    tol = dpi * 0.04
    parent = list(range(len(hlines) + len(vlines)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, (hy, hx0, hx1) in enumerate(hlines):
        for j, (vx, vy0, vy1) in enumerate(vlines):
            if hx0 - tol <= vx <= hx1 + tol and vy0 - tol <= hy <= vy1 + tol:
                parent[find(i)] = find(len(hlines) + j)
    groups = defaultdict(lambda: ([], []))
    for i in range(len(hlines)):
        groups[find(i)][0].append(hlines[i])
    for j in range(len(vlines)):
        groups[find(len(hlines) + j)][1].append(vlines[j])

    def cluster(vals):
        vals = sorted(vals)
        out = []
        for v in vals:
            if out and v - out[-1][-1] <= tol * 2:
                out[-1].append(v)
            else:
                out.append([v])
        return [sum(c) / len(c) for c in out]

    tables = []
    for hs, vs in groups.values():
        rows, cols = cluster([h[0] for h in hs]), cluster([v[0] for v in vs])
        if len(rows) < 2 or len(cols) < 2:
            continue
        tables.append({"bbox": [cols[0], rows[0], cols[-1], rows[-1]], "rows": rows, "cols": cols})
    lines = (hmask | vmask)
    return sorted(tables, key=lambda t: t["bbox"][1]), lines


# ------------------------------------------------------------ bold

def stroke_width(mask, box):
    """Average horizontal ink run length inside box: a proxy for how thick the letters are."""
    import numpy as np
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    m = mask[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    if m.size == 0:
        return 0.0
    ink = int(m.sum())
    starts = int((m[:, 1:] & ~m[:, :-1]).sum() + m[:, 0].sum())
    return ink / starts if starts else 0.0


def mark_bold(lines, mask):
    """lines: [{bbox, height}] -> sets line['bold'] when strokes are clearly thicker than the page's usual text."""
    import statistics
    rel = []
    for ln in lines:
        sw = stroke_width(mask, ln["bbox"])
        h = max(1.0, ln["height"])
        ln["_sw"] = sw / h
        rel.append(ln["_sw"])
    if not rel:
        return
    base = statistics.median(rel)
    for ln in lines:
        ln["bold"] = base > 0 and ln["_sw"] > base * 1.22


# ------------------------------------------------------------ alignment and columns

def content_margins(boxes, page_w):
    """Left/right edges of the text, measured on real text lines only (specks at the edge are ignored)."""
    real = [b for b in boxes if b[2] - b[0] > page_w * 0.25] or boxes
    if not real:
        return page_w * 0.1, page_w * 0.9
    return min(b[0] for b in real), max(b[2] for b in real)


def alignment(box, line_boxes, left, right, region=None):
    """'left' | 'center' | 'right' | 'justify' for a block inside [left, right] (or a column region)."""
    l, r = region or (left, right)
    width = max(1.0, r - l)
    x0, _, x1, _ = box
    gap_l, gap_r = x0 - l, r - x1
    centre_off = abs((x0 + x1) / 2 - (l + r) / 2)
    if len(line_boxes) >= 3:
        own_r = max(lb[2] for lb in line_boxes)
        own_w = max(1.0, own_r - min(lb[0] for lb in line_boxes))
        full = [lb for lb in line_boxes[:-1] if own_r - lb[2] < own_w * 0.015]
        if len(full) >= len(line_boxes[:-1]) * 0.8 and own_w > width * 0.6:
            return "justify"
    centres = [abs((lb[0] + lb[2]) / 2 - (l + r) / 2) for lb in line_boxes] or [centre_off]
    if max(centres) < width * 0.04 and gap_l > width * 0.05:
        return "center"
    if gap_r < width * 0.03 and gap_l > width * 0.2:
        return "right"
    return "left"


def merge_stacked_groups(items, line_h):
    """Consecutive side-by-side rows with the same columns (a letterhead) become one group with rows."""
    groups = defaultdict(list)
    for it in items:
        if it.get("group") is not None:
            groups[it["group"]].append(it)
    order = sorted(groups, key=lambda g: min(i["bbox"][1] for i in groups[g]))
    merged_into = {}
    for a, b in zip(order, order[1:]):
        ga = merged_into.get(a, a)
        A, B = groups[ga], groups[b]
        ncols_a = {i["col"] for i in A}
        ncols_b = {i["col"] for i in B}
        gap = min(i["bbox"][1] for i in B) - max(i["bbox"][3] for i in A)
        between = [i for i in items if i.get("group") is None and
                   max(i2["bbox"][3] for i2 in A) <= i["bbox"][1] <= min(i2["bbox"][1] for i2 in B)]
        if ncols_a == ncols_b and gap < 2.5 * line_h and not between:
            for i in B:
                i["group"] = ga
            groups[ga] = A + B
            merged_into[b] = ga
    return items


def column_alignment(items, regions):
    """Inside a group: items whose centres line up with the column's other items are centred;
    items ending at the column's right edge are right-aligned."""
    out = {}
    cols = defaultdict(list)
    for it in items:
        if it.get("group") is not None:
            cols[(it["group"], it["col"])].append(it)
    for key, members in cols.items():
        x0, x1 = regions[key]
        w = max(1.0, x1 - x0)
        centres = sorted((m["bbox"][0] + m["bbox"][2]) / 2 for m in members)
        widths = [m["bbox"][2] - m["bbox"][0] for m in members]
        for m in members:
            c = (m["bbox"][0] + m["bbox"][2]) / 2
            peers = [cc for cc in centres if abs(cc - c) < w * 0.03]
            if len(peers) >= 2 and max(widths) - min(widths) > w * 0.05:
                out[id(m)] = "center"
            elif x1 - m["bbox"][2] < w * 0.03 and m["bbox"][0] - x0 > w * 0.15:
                out[id(m)] = "right"
            elif abs(c - (x0 + x1) / 2) < w * 0.04 and m["bbox"][0] - x0 > w * 0.05:
                out[id(m)] = "center"
            else:
                out[id(m)] = "left"
    return out


def column_regions(items, left, right):
    """(group, col) -> (x0, x1): the page width split at the gaps between a group's columns."""
    spans = defaultdict(lambda: [1e9, -1e9])
    for it in items:
        if it.get("group") is not None:
            sp = spans[(it["group"], it["col"])]
            sp[0], sp[1] = min(sp[0], it["bbox"][0]), max(sp[1], it["bbox"][2])
    out = {}
    for g in {k[0] for k in spans}:
        cols = sorted(c for (gg, c) in spans if gg == g)
        for i, c in enumerate(cols):
            x0 = left if i == 0 else (spans[(g, cols[i - 1])][1] + spans[(g, c)][0]) / 2
            x1 = right if i == len(cols) - 1 else (spans[(g, c)][1] + spans[(g, cols[i + 1])][0]) / 2
            out[(g, c)] = (x0, x1)
    return out


def half_region(box, left, right):
    """A block that sits entirely in the left or right half is aligned within that half
    (e.g. the signature block on the right of a letter); otherwise the full width."""
    mid = (left + right) / 2
    if box[0] >= mid - (right - left) * 0.02:
        return (mid, right)
    if box[2] <= mid + (right - left) * 0.02 and (box[2] - box[0]) < (right - left) * 0.45:
        return (left, mid)
    return None


def column_groups(items, page_w):
    """Items side by side (overlapping vertically, separate horizontally) -> same group id.
    items: [{bbox}] -> sets item['group'] (None when alone) and item['col'] (0-based)."""
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        a = items[i]["bbox"]
        for j in range(i + 1, n):
            b = items[j]["bbox"]
            v_overlap = min(a[3], b[3]) - max(a[1], b[1])
            h_gap = max(a[0], b[0]) - min(a[2], b[2])
            if v_overlap > 0.4 * min(a[3] - a[1], b[3] - b[1]) and h_gap > page_w * 0.02:
                parent[find(i)] = find(j)
    comps = defaultdict(list)
    for i in range(n):
        comps[find(i)].append(i)
    gid = 0
    for members in comps.values():
        if len(members) < 2:
            items[members[0]]["group"] = None
            items[members[0]]["col"] = 0
            continue
        # columns = clusters of x-ranges; then pull in items stacked under a column in the same vertical span
        xs = sorted(members, key=lambda k: items[k]["bbox"][0])
        cols, cur = [], [xs[0]]
        for k in xs[1:]:
            if items[k]["bbox"][0] > max(items[m]["bbox"][2] for m in cur) - page_w * 0.01:
                cols.append(cur)
                cur = [k]
            else:
                cur.append(k)
        cols.append(cur)
        for c, cm in enumerate(cols):
            for k in cm:
                items[k]["group"], items[k]["col"] = gid, c
        gid += 1
    # Items directly under a group, inside its vertical band and one column's x-range, belong to it too
    groups = defaultdict(list)
    for i, it in enumerate(items):
        if it.get("group") is not None:
            groups[it["group"]].append(i)
    for g, members in groups.items():
        y0 = min(items[k]["bbox"][1] for k in members)
        y1 = max(items[k]["bbox"][3] for k in members)
        for i, it in enumerate(items):
            if it.get("group") is None and y0 - 2 <= it["bbox"][1] and it["bbox"][3] <= y1 + 2:
                for k in members:
                    kb = items[k]["bbox"]
                    if it["bbox"][0] >= kb[0] - page_w * 0.05 and it["bbox"][2] <= kb[2] + page_w * 0.05:
                        it["group"], it["col"] = g, items[k]["col"]
                        break
    return items


# ------------------------------------------------------------ stamps and signatures

def colored_regions(rgb, dpi):
    """Boxes of red/blue ink (stamps, signatures). rgb: HxWx3 uint8 array."""
    import numpy as np
    m = colored_mask(rgb)
    if m.sum() < (dpi * 0.05) ** 2:
        return []
    f = 8                                            # work on a coarse grid
    H, W = m.shape
    hh, ww = H // f, W // f
    coarse = m[:hh * f, :ww * f].reshape(hh, f, ww, f).any(axis=(1, 3))
    seen = np.zeros_like(coarse)
    boxes = []
    for y in range(hh):
        for x in range(ww):
            if coarse[y, x] and not seen[y, x]:
                stack, ys, xs = [(y, x)], [], []
                seen[y, x] = True
                while stack:
                    cy, cx = stack.pop()
                    ys.append(cy)
                    xs.append(cx)
                    for ny in range(cy - 2, cy + 3):          # 2-cell reach joins broken stamp rings
                        for nx in range(cx - 2, cx + 3):
                            if 0 <= ny < hh and 0 <= nx < ww and coarse[ny, nx] and not seen[ny, nx]:
                                seen[ny, nx] = True
                                stack.append((ny, nx))
                x0, y0, x1, y1 = min(xs) * f, min(ys) * f, (max(xs) + 1) * f, (max(ys) + 1) * f
                if (x1 - x0) >= dpi * 0.25 and (y1 - y0) >= dpi * 0.2:
                    pad = int(dpi * 0.03)
                    boxes.append([max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)])
    return boxes


def row_lists(items, content_w):
    """A list laid out as rows - "1. Ông A, Trưởng Ban ...      - Tổ trưởng" - is not two columns:
    each row is read left to right. Such groups get item['lrow'] ids instead of a group."""
    groups = defaultdict(list)
    for it in items:
        if it.get("group") is not None:
            groups[it["group"]].append(it)
    rid = max([it.get("lrow") or 0 for it in items] + [0]) + 1
    for g, members in groups.items():
        last = max(m["col"] for m in members)
        right = [m for m in members if m["col"] == last]
        left = [m for m in members if m["col"] < last]
        narrow = max(m["bbox"][2] - m["bbox"][0] for m in right) < content_w * 0.3
        single = all(len(m.get("line_boxes") or [1]) == 1 for m in right)

        def partner(r):
            # a real list row sits on the same line as its partner (centres within a third of a line);
            # a block of text that merely runs alongside (a signature box) does not
            h = r["bbox"][3] - r["bbox"][1]
            cy = (r["bbox"][1] + r["bbox"][3]) / 2
            best = [l for l in left if abs((l["bbox"][1] + l["bbox"][3]) / 2 - cy) < 0.3 * h]
            return min(best, key=lambda l: abs(l["bbox"][1] - r["bbox"][1])) if best else None
        pairs = [(r, partner(r)) for r in right]
        if not (narrow and single and len(right) >= 2 and sum(1 for _, p in pairs if p) >= 0.6 * len(right)):
            continue
        for m in members:
            m["group"], m["col"] = None, 0
        for r, p in pairs:
            if p is not None and p.get("lrow") is None:
                p["lrow"] = r["lrow"] = rid
                rid += 1
            elif p is not None:
                r["lrow"] = p["lrow"]
