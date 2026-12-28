"""Curve geometry: bezier segments, evaluation, drawing commands, bounds, extrapolation."""

import bisect
import math

from .loops import cycles, mirror
from .model import EPS, LINEAR, OTHER, SPLINE, STEP, sample_key


def bez(p0, p1, p2, p3, u):
    a = 1.0 - u
    return a * a * a * p0 + 3 * a * a * u * p1 + 3 * a * u * u * p2 + u * u * u * p3


def bez_d(p0, p1, p2, p3, u):
    a = 1.0 - u
    return 3 * a * a * (p1 - p0) + 6 * a * u * (p2 - p1) + 3 * u * u * (p3 - p2)


def solve_u(x0, x1, x2, x3, x, u0=None):
    """Bezier parameter for abscissa x (x-monotone curve). Newton + bisection.
    u0: a start guess (the solution for nearly the same curve) instead of the chord's.
    bez() and bez_d() are written out inline - the same arithmetic, bit for bit, without two
    Python calls per step (fitting handle lengths to Houdini's curve runs this ~100k times)."""
    if x <= x0:
        return 0.0
    if x >= x3:
        return 1.0
    lo, hi = 0.0, 1.0
    u = u0 if u0 is not None and 0.0 < u0 < 1.0 else (x - x0) / (x3 - x0)
    d10, d21, d32 = x1 - x0, x2 - x1, x3 - x2
    for _ in range(48):
        a = 1.0 - u
        fx = a * a * a * x0 + 3 * a * a * u * x1 + 3 * a * u * u * x2 + u * u * u * x3 - x
        if abs(fx) < 1e-10:
            break
        if fx > 0:
            hi = u
        else:
            lo = u
        d = 3 * a * a * d10 + 6 * a * u * d21 + 3 * u * u * d32
        nu = u - fx / d if abs(d) > 1e-12 else -1.0
        u = nu if lo < nu < hi else 0.5 * (lo + hi)
    return u


def segment_ctrl(k0, k1):
    """Control points (x0,y0,x1,y1,x2,y2,x3,y3) of the spline segment k0 -> k1.
    The segment arrives at k1.arrive() (Houdini in-value) and k1's left handle is relative to it."""
    y3 = k1.arrive()
    return (k0.frame, k0.value, k0.frame + k0.rt, k0.value + k0.rv,
            k1.frame + k1.lt, y3 + k1.lv, k1.frame, y3)


def _samples(ch, i):
    keys = ch.keys
    return ch.samples.get(sample_key(keys[i], keys[i + 1])) if ch.samples else None


def _lerp_samples(pts, k0, k1, frame):
    prev = (k0.frame, k0.value)
    for f, v in list(pts) + [(k1.frame, k1.arrive())]:
        if frame <= f:
            fa, va = prev
            return va + (v - va) * ((frame - fa) / (f - fa) if f > fa else 0.0)
        prev = (f, v)
    return k1.arrive()


def eval_segment(k0, k1, frame):
    if k0.interp == STEP:
        return k0.value
    if k0.interp == LINEAR:
        span = k1.frame - k0.frame
        return k0.value + (k1.arrive() - k0.value) * ((frame - k0.frame) / span if span > EPS else 0.0)
    x0, y0, x1, y1, x2, y2, x3, y3 = segment_ctrl(k0, k1)
    return bez(y0, y1, y2, y3, solve_u(x0, x1, x2, x3, frame))


def _eval_inside(ch, frame):
    keys = ch.keys
    lo, hi = 0, len(keys) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if keys[mid].frame <= frame:
            lo = mid
        else:
            hi = mid
    k0, k1 = keys[lo], keys[hi]
    pts = _samples(ch, lo)
    if pts:
        return _lerp_samples(pts, k0, k1, frame)
    if k0.interp == OTHER:
        return None
    return eval_segment(k0, k1, frame)


def _segment_end_slope(ch, i, at_start):
    """Derivative (value per frame) of segment i -> i+1 at its start or end."""
    keys = ch.keys
    k0, k1 = keys[i], keys[i + 1]
    span = k1.frame - k0.frame
    if span <= EPS or k0.interp == STEP:
        return 0.0
    if k0.interp == LINEAR:
        return (k1.arrive() - k0.value) / span
    pts = _samples(ch, i)
    if pts or k0.interp == OTHER:
        seq = [(k0.frame, k0.value)] + list(pts or []) + [(k1.frame, k1.arrive())]
        (fa, va), (fb, vb) = (seq[0], seq[1]) if at_start else (seq[-2], seq[-1])
        return (vb - va) / (fb - fa) if fb > fa else 0.0
    x0, y0, x1, y1, x2, y2, x3, y3 = segment_ctrl(k0, k1)
    # tangent direction at the end point; falls back to the next control point for zero-length handles
    if at_start:
        for (xa, ya) in ((x1, y1), (x2, y2), (x3, y3)):
            if xa - x0 > EPS:
                return (ya - y0) / (xa - x0)
    else:
        for (xa, ya) in ((x2, y2), (x1, y1), (x0, y0)):
            if x3 - xa > EPS:
                return (y3 - ya) / (x3 - xa)
    return 0.0


def evaluate(ch, frame, bounded=True):
    """Value of the channel at frame incl. extrapolation; None if it depends on Houdini.
    A loop stored in Houdini ends at its sentinel key (ch.loop_bounds): past it Houdini holds the
    value the loop has there (bounded=False: the endless loop). A loop of n cycles holds the value
    it ends on from the end of its last cycle (bounded or not)."""
    keys = ch.keys
    if not keys:
        return None
    if bounded:
        lb = getattr(ch, "loop_bounds", None)
        if lb:
            if lb[0] is not None and frame < lb[0]:
                frame = lb[0]
            elif lb[1] is not None and frame > lb[1]:
                frame = lb[1]
    if len(keys) == 1:
        return keys[0].value
    first, last = keys[0].frame, keys[-1].frame
    if frame == last:
        return keys[-1].value
    if first <= frame < last:
        return _eval_inside(ch, frame)
    before = frame < first
    mode = ch.extrap_before if before else ch.extrap_after
    span = last - first
    count = cycles(ch, before)
    if count and span > EPS and (frame <= first - count * span if before else frame >= last + count * span):
        return cycles_end_value(ch, before, count)
    if mode == "pingpong" and span > EPS:
        # C4D Oscillate: forward, backward, forward... (time mirrored)
        local = mirror(frame, first, span)
        # at the turning points the curve only arrives at the last key (its in-value / held step)
        return _eval_inside(ch, local) if local < last else end_arrival(ch)
    if mode in ("cycle", "cycleoffset", "oscillate") and span > EPS:
        # a time exactly on a cycle boundary: after the keys the next cycle's start, before them the
        # previous cycle's end (Houdini's Cycle, measured; where n cycles stop, see above)
        n = math.ceil((frame - last) / span) if before else math.floor((frame - first) / span)
        local = frame - n * span
        v = _eval_inside(ch, local) if local < last else keys[-1].value
        if v is None:
            return None
        v_end = loop_end_value(ch, before)
        if mode == "cycleoffset":
            v += n * (v_end - keys[0].value)
        elif mode == "oscillate" and n % 2:
            # Houdini's Oscillate flips the VALUES every other cycle (not time): v' = v_first + v_end - v
            v = keys[0].value + v_end - v
        return v
    if mode == "slope":
        # Houdini "Slope": continue with the curve's actual derivative at its end
        if before:
            return keys[0].value + _segment_end_slope(ch, 0, True) * (frame - first)
        return keys[-1].value + _segment_end_slope(ch, len(keys) - 2, False) * (frame - last)
    # "hold" and Houdini "Extend" (which holds for bezier/linear/constant segments)
    return keys[0].value if before else keys[-1].value


def end_arrival(ch):
    """Value the curve approaches at its last key from the left (in-value, or the held step value)."""
    keys = ch.keys
    if len(keys) < 2:
        return keys[-1].value if keys else 0.0
    prev = keys[-2]
    return prev.value if prev.interp == STEP else keys[-1].arrive()


def cycles_end_value(ch, before, n):
    """The value a loop of n cycles ends on (Houdini holds it from there on): the curve's end -
    before the first key, its start - after n repeats, plus n offsets for Offset Repeat; a ping-pong
    is at the far end of the curve after an odd number of passes."""
    keys = ch.keys
    mode = ch.extrap_before if before else ch.extrap_after
    v_first, v_end = keys[0].value, end_arrival(ch)
    if mode == "pingpong":
        return (v_end if n % 2 else v_first) if before else (v_first if n % 2 else v_end)
    v = v_first if before else v_end
    if mode == "cycleoffset":
        v += (-n if before else n) * (loop_end_value(ch, before) - v_first)
    return v


def loop_end_value(ch, before):
    """The end value Cycle Offset / Oscillate work with, as Houdini 21 does it (measured): before the
    first key the curve's arrival at the last key, after the last key that key's own (out) value -
    each side stays continuous at the key it starts from. The two differ only when the last key's
    value is untied or the segment into it is a step."""
    if before:
        return end_arrival(ch)
    return ch.keys[-1].value if ch.keys else 0.0


def extrapolation_slope(ch, before):
    """Slope used to draw 'slope' extrapolation."""
    if len(ch.keys) < 2:
        return 0.0
    return _segment_end_slope(ch, 0, True) if before else _segment_end_slope(ch, len(ch.keys) - 2, False)


def path_commands(ch, f_lo=None, f_hi=None):
    """Drawing commands in curve space: ('M', x, y), ('L', x, y), ('C', x1, y1, x2, y2, x3, y3).
    With f_lo/f_hi only the segments overlapping that frame range (what is on screen)."""
    keys = ch.keys
    if not keys:
        return []
    i0, i1 = 0, len(keys) - 1
    if f_lo is not None or f_hi is not None:
        frames = [k.frame for k in keys]
        if f_lo is not None:
            i0 = max(0, bisect.bisect_right(frames, f_lo) - 1)
        if f_hi is not None:
            i1 = min(len(keys) - 1, bisect.bisect_left(frames, f_hi))
    cmds = [("M", keys[i0].frame, keys[i0].value)]
    for i in range(i0, i1):
        k0, k1 = keys[i], keys[i + 1]
        pts = _samples(ch, i)
        if pts:
            for f, v in pts:
                cmds.append(("L", f, v))
            cmds.append(("L", k1.frame, k1.arrive()))
        elif k0.interp == STEP:
            # constant() holds k0's value up to k1 and then jumps to k1's own value: an in-value
            # is never reached on a step segment
            cmds.append(("L", k1.frame, k0.value))
            cmds.append(("L", k1.frame, k1.value))
            continue
        elif k0.interp in (LINEAR, OTHER):
            cmds.append(("L", k1.frame, k1.arrive()))
        else:
            _, _, x1, y1, x2, y2, x3, y3 = segment_ctrl(k0, k1)
            cmds.append(("C", x1, y1, x2, y2, x3, y3))
        if k1.in_value is not None and k1.in_value != k1.value:
            cmds.append(("L", k1.frame, k1.value))
    return cmds


def bounds(ch, include_handles=True, frames=None):
    """(fmin, fmax, vmin, vmax) of keys (and handles) - optionally only keys in `frames` set."""
    xs, ys = [], []
    for i, k in enumerate(ch.keys):
        if frames is not None and round(k.frame, 4) not in frames:
            continue
        xs.append(k.frame)
        ys.append(k.value)
        if k.in_value is not None and not (i > 0 and ch.keys[i - 1].interp == STEP):
            ys.append(k.in_value)
        if include_handles and k.interp == SPLINE and i + 1 < len(ch.keys):
            ys.append(k.value + k.rv)
        if include_handles and i > 0 and ch.keys[i - 1].interp == SPLINE:
            ys.append(k.arrive() + k.lv)
    if frames is None:
        for pts in ch.samples.values():
            for f, v in pts:
                ys.append(v)
    if not xs:
        return None
    return min(xs), max(xs), min(ys), max(ys)


def value_extent(ch):
    """(lo, hi) of the values the curve itself passes through between its first and last key: keys,
    in-values, Houdini's samples and the exact extremes inside spline segments (overshoot) - not the
    handle ends. None without keys."""
    lo = hi = None
    y_prev = None
    for cmd in path_commands(ch):
        if cmd[0] == "C":
            p0, p1, p2, p3 = y_prev, cmd[2], cmd[4], cmd[6]
            ys = [p3]
            # y(u) is a cubic: its extremes are where the quadratic y'(u) / 3 = A u^2 + B u + C is 0
            a, b, c = p1 - p0, p2 - p1, p3 - p2
            qa, qb, qc = a - 2.0 * b + c, 2.0 * (b - a), a
            tol = 1e-12 * (abs(a) + abs(b) + abs(c))
            roots = []
            if abs(qa) <= tol:
                if abs(qb) > tol:
                    roots = [-qc / qb]
            else:
                disc = qb * qb - 4.0 * qa * qc
                if disc >= 0.0:
                    s = math.sqrt(disc)
                    roots = [(-qb + s) / (2.0 * qa), (-qb - s) / (2.0 * qa)]
            ys.extend(bez(p0, p1, p2, p3, u) for u in roots if 0.0 < u < 1.0)
            y_prev = p3
        else:
            ys = [cmd[2]]
            y_prev = cmd[2]
        for y in ys:
            if lo is None or y < lo:
                lo = y
            if hi is None or y > hi:
                hi = y
    return None if lo is None else (lo, hi)


def clamp_handles(ch):
    """Keep every handle inside its segment so the curve stays a function of time
    (angle preserved, only the length shrinks). A handle without time extent has no value extent."""
    keys = ch.keys
    n = len(keys)
    for k in keys:
        if k.lt > -EPS:
            k.lt, k.lv = 0.0, 0.0
        if k.rt < EPS:
            k.rt, k.rv = 0.0, 0.0
    for i, k in enumerate(keys):
        if i + 1 < n:
            span = keys[i + 1].frame - k.frame
            if k.rt > span > EPS:
                s = span / k.rt
                k.rt *= s
                k.rv *= s
        if i > 0:
            span = k.frame - keys[i - 1].frame
            if -k.lt > span > EPS:
                s = span / -k.lt
                k.lt *= s
                k.lv *= s


def fit_handle_lengths(k0, k1, s0, s1, samples, iters=30, start=None, free=(True, True)):
    """Handle lengths (a, b) in frames for segment k0->k1 with fixed slopes s0/s1 (value per frame)
    that best reproduce `samples` [(frame, value)]. Gauss-Newton, lengths kept in [0, span].
    `free` says which of the two lengths may change (the other stays at `start`)."""
    span = k1.frame - k0.frame
    if span <= EPS or not samples:
        return span / 3.0, span / 3.0
    fa, fb = free
    f0, v0, f3, y3 = k0.frame, k0.value, k1.frame, k1.arrive()

    def resid(a, b, us):
        """Residuals at lengths (a, b) and the bezier parameters of the samples there. `us`: the
        parameters at a nearby (a, b) - Newton then starts next to the answer."""
        x1, y1 = f0 + a, v0 + s0 * a
        x2, y2 = f3 - b, y3 - s1 * b
        out, nus = [], []
        for (f, v), u0 in zip(samples, us):
            u = solve_u(f0, x1, x2, f3, f, u0)
            nus.append(u)
            m = 1.0 - u                       # bez(v0, y1, y2, y3, u), inline
            out.append(m * m * m * v0 + 3 * m * m * u * y1 + 3 * m * u * u * y2 + u * u * u * y3 - v)
        return out, nus

    def cost(r):
        return sum(x * x for x in r)

    a = b = span / 3.0
    if start is not None:
        a = min(span, max(0.0, start[0])) if not fa or start[0] > EPS else a
        b = min(span, max(0.0, start[1])) if not fb or start[1] > EPS else b
    r, us = resid(a, b, [None] * len(samples))
    c = cost(r)
    h = 1e-4 * span
    if not fa and not fb:
        return a, b
    for _ in range(iters):
        # forward differences, backward at the upper bound (a length sitting at the full span -
        # common for Houdini's long auto-slope accels - must still be able to shrink); a length
        # that is not free needs no derivative
        ha = h if a + h <= span else -h
        hb = h if b + h <= span else -h
        ja = [(x - y) / ha for x, y in zip(resid(a + ha, b, us)[0], r)] if fa else [0.0] * len(r)
        jb = [(x - y) / hb for x, y in zip(resid(a, b + hb, us)[0], r)] if fb else [0.0] * len(r)
        saa = sum(x * x for x in ja) + 1e-12
        sbb = sum(x * x for x in jb) + 1e-12
        sab = sum(x * y for x, y in zip(ja, jb))
        ga = sum(x * y for x, y in zip(ja, r))
        gb = sum(x * y for x, y in zip(jb, r))
        det = saa * sbb - sab * sab
        if not fb:
            da, db = -ga / saa, 0.0
        elif not fa:
            da, db = 0.0, -gb / sbb
        elif abs(det) < 1e-18:
            da, db = -ga / saa, -gb / sbb
        else:
            da = -(sbb * ga - sab * gb) / det
            db = -(saa * gb - sab * ga) / det
        step = 1.0
        while step > 1e-4:
            na = min(span, max(0.0, a + step * da))
            nb = min(span, max(0.0, b + step * db))
            nr, nus = resid(na, nb, us)
            nc = cost(nr)
            if nc < c:
                a, b, r, c, us = na, nb, nr, nc, nus
                break
            step *= 0.5
        else:
            break
        if c < 1e-20:
            break
    return a, b
