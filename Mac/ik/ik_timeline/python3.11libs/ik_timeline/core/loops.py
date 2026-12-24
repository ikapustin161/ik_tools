"""
Loops (Cinema 4D track Before / After) and how they are stored in Houdini. Pure Python.

C4D mode        ours           Houdini
Constant        hold           keyframe extrapolation Hold
Continue        slope          Slope
Repeat          cycle          Cycle
Offset Repeat   cycleoffset    Cycle Offset   (+ (last - first) per cycle; checked in C4D 2026)
Oscillate       pingpong       -- (Houdini's own Oscillate flips the VALUES every other cycle,
                                  C4D plays the curve backwards: 0-10-0 keeps its peak)

A ping-pong is stored so that Houdini evaluates it by itself (viewport, render, no panel needed):
a segment expression reads the channel at the mirrored time and runs up to a sentinel key just
outside the scene range (sentinel_frames: the scene plus a margin; it follows the scene range).
    after : the last key's segment is the expression; a plain sentinel key after the scene end
    before: a sentinel key before the scene start whose segment is the expression
Past a sentinel Houdini holds its value: the sentinel carries the loop's value there.
Each expression ends in "+ 0 * <sentinel time>" - the reader finds its sentinel by that (a key the
user adds after the last key is then never mistaken for it). Loops written before 0.2.3 have no
such tail and a sentinel LOOP_SPAN_SEC away; they are recognised and moved on the next write.
Houdini's native cycles repeat the whole key range, which would then include a sentinel, so while
one side is a ping-pong the cycle modes of the other side (and Houdini's own Oscillate, if it was
set in Houdini's editor) are stored the same way.
The reader recognises these expressions by their exact form and hides the sentinel keys.

A number of cycles (C4D's repetitions; 0 = endless) is stored the same way: the sentinel sits
exactly where the last cycle ends - the curve's span n times past the last key (before: before the
first key) - and carries the value the loop ends on, which Houdini holds from there on. The count
itself is a second tail, "+ 0 * <cycles>", so a loop whose keys were edited outside the panel is
rebuilt with it. One cycle is one span of the curve: for a ping-pong, one pass (back, or forth).
"""

import math
import re

LOOP_SPAN_SEC = 10000.0     # sentinel distance of loops written before 0.2.3 (seconds)
PAD_MIN_SEC = 2.0           # sentinels sit this far outside the scene range at least ...
PAD_SCENE = 0.25            # ... or a quarter of the scene's length
LOOP_EPS_SEC = 1e-4         # the channel is never read closer than this before the last key
#                             (outside Houdini's ~4e-5 s key snapping window)
CYCLE_MODES = ("cycle", "cycleoffset", "pingpong", "oscillate")
COUNTED = ("cycle", "cycleoffset", "pingpong")   # the modes the menu gives a number of cycles
MAX_CYCLES = 999

# menu order: (label, mode)
MENU = [("Constant", "hold"), ("Continue", "slope"), ("Repeat", "cycle"), ("Offset Repeat", "cycleoffset"),
        ("Oscillate (Ping-Pong)", "pingpong")]


def to_time(frame, fps):
    """Houdini time of a frame ($T = ($F - 1) / $FPS)."""
    return (frame - 1.0) / fps


def cycles(ch, before):
    """How many cycles a side loops for: 0 = endless (also for the modes that don't repeat)."""
    mode = ch.extrap_before if before else ch.extrap_after
    n = getattr(ch, "cycles_before" if before else "cycles_after", 0) or 0
    return min(int(n), MAX_CYCLES) if mode in COUNTED and n > 0 else 0


def expr_sides(ch):
    """{"before"/"after": mode} for the sides stored as sentinel + expression: while a side is a
    ping-pong or runs a number of cycles (Houdini has neither), every cycling side."""
    keys = ch.keys
    if len(keys) < 2 or keys[-1].frame - keys[0].frame < 1e-3:
        return {}
    b, a = ch.extrap_before, ch.extrap_after
    if "pingpong" not in (b, a) and not cycles(ch, True) and not cycles(ch, False):
        return {}
    out = {}
    if b in CYCLE_MODES:
        out["before"] = b
    if a in CYCLE_MODES:
        out["after"] = a
    return out


def native_mode(mode, stored_as_expr):
    """Houdini keyframe extrapolation for a side. A ping-pong that can't be stored yet (a single
    key) is parked as Houdini's Oscillate - identical to Hold for one key - so it survives until
    there are two keys."""
    if stored_as_expr:
        return "hold"
    if mode == "pingpong":
        return "oscillate"
    return mode


def _num(x):
    x = float(x) + 0.0                            # -0.0 -> 0.0 (else "-0.0" unparenthesised)
    return repr(x) if x >= 0 else "(%r)" % x     # "$T - (-1.5)", never "$T - -1.5"


def _templates():
    """The exact expression forms, as format strings over NAME, HI, TS, TE, TL, P, V, VO, V0, KMIN,
    keyed (mode, form). At (and just before) the last key the value comes from V = the curve's
    arrival value there, never through cht(): Houdini evaluates a key's own time through the segment
    that STARTS there - this expression - and a recursive read returns 0. VO: the end value the
    offset per cycle is measured from (see curve.loop_end_value; expressions written before 0.2.1
    used V here, same form).
    Whole cycles are counted with floor / ceil and a hair of slack (1e-6 of a cycle - Houdini reads a
    key's value that close to it anyway), so a time exactly on a cycle boundary - every whole frame
    there when the keys sit on whole frames - is not left to rounding: after the keys it starts the
    next cycle, before them it ends the previous one, as Houdini's own Cycle does (measured, 21.0).
    Forms: "after" / "before" (endless) / "before_n" (n cycles: the earliest time, n cycles back,
    is the start of the last cycle - KMIN = -n) and "old": what 0.3.11 and earlier wrote (the cycle
    by a double %, so a boundary was down to rounding) - still read, rewritten on the next write."""
    base = 'if((%s) < {HI}, cht("{NAME}", min({HI}, %s)), {V})'
    ping = "{TS} + {TL} - abs(((($T - {TS}) % {P}) + {P}) % {P} - {TL})"
    out = {("pingpong", form): base % (ping, ping) for form in ("after", "before", "before_n", "old")}
    whole = {"old": "floor(($T - {TS}) / {TL})",
             "after": "floor(($T - {TS}) / {TL} + 1e-06)",
             "before": "ceil(($T - {TE}) / {TL} - 1e-06)",
             "before_n": "max({KMIN}, ceil(($T - {TE}) / {TL} - 1e-06))"}
    for form, k in whole.items():
        cyc = "{TS} + ((($T - {TS}) % {TL}) + {TL}) % {TL}" if form == "old" else "$T - %s * {TL}" % k
        b = base % (cyc, cyc)
        out[("cycle", form)] = b
        out[("cycleoffset", form)] = b + ' + %s * ({VO} - cht("{NAME}", {TS}))' % k
        # Houdini's Oscillate: every other cycle the values flip, v' = first + end - v (hscript's %
        # keeps the sign, so an odd negative cycle number is -1: true as well)
        out[("oscillate", form)] = "if(%s %% 2, {V0} + {VO} - (%s), %s)" % (k, b, b)
    for mode in ("cycle", "cycleoffset", "oscillate"):
        # the last key's own time is evaluated through this expression too (its segment starts there),
        # where one whole cycle has passed: the key's value there, not the next cycle's start
        out[(mode, "after")] = "if($T < {TE} + 1e-06 * {TL}, {VO}, %s)" % out[(mode, "after")]
    return out


_TPL = _templates()


def sentinel_frames(first, last, g0, g1, fps, counts=(0, 0)):
    """(before, after) sentinel frames for keys first..last in a scene g0..g1: an endless loop runs
    past both, by max(PAD_MIN_SEC, PAD_SCENE of the scene), on whole frames; a loop of n cycles
    (counts: before, after) ends exactly n spans of the curve away from it."""
    pad = max(PAD_MIN_SEC * fps, PAD_SCENE * (g1 - g0))
    span = last - first
    nb, na = counts
    return (first - nb * span if nb else float(math.floor(min(first, g0) - pad)),
            last + na * span if na else float(math.ceil(max(last, g1) + pad)))


def expression(mode, name, ts, te, v_end, v_offset=None, v_first=0.0, sentinel=None, count=0, side="after"):
    """Segment expression (hscript) for a loop mode over the key range [ts, te] (seconds); v_end is
    the value the curve arrives at in the last key, v_offset the end value a Cycle Offset adds per
    cycle / an Oscillate flips around (with v_first, the first key's value; default v_end - see
    curve.loop_end_value); sentinel: the time (s) of the sentinel key the loop runs to; count: the
    number of cycles (0: endless); side: "after" (on the last key) or "before" (on the sentinel)."""
    tl = te - ts
    form = "after" if side == "after" else ("before_n" if count else "before")
    e = _TPL[(mode, form)].format(NAME=name, HI=_num(te - LOOP_EPS_SEC), TS=_num(ts), TE=_num(te), TL=_num(tl),
                                  P=_num(2.0 * tl), V=_num(v_end), VO=_num(v_end if v_offset is None else v_offset),
                                  V0=_num(v_first), KMIN=_num(-int(count)))
    if sentinel is not None:
        e += _TAIL + _num(sentinel)
        if count:
            e += _TAIL + "%d" % int(count)
    return e


_NUM = r"(?:[0-9.]+(?:e[-+]?[0-9]+)?|\(-[0-9.]+(?:e[-+]?[0-9]+)?\))"
_TAIL = " + 0 * "
_TAIL_RX = re.compile("^(.*)" + re.escape(_TAIL) + "(" + _NUM + ")$")
_COUNT_RX = re.compile("^(.*)" + re.escape(_TAIL) + "(" + _NUM + ")" + re.escape(_TAIL) + "([0-9]+)$")


def _regex(tpl):
    num = _NUM
    rx = re.escape(tpl)
    for tok in ("NAME", "HI", "TS", "TE", "TL", "P", "V", "VO", "V0", "KMIN"):
        rx = rx.replace(re.escape("{%s}" % tok), r'[A-Za-z0-9_:.]+' if tok == "NAME" else num)
    return re.compile("^" + rx + "$")


_RX = [(mode, _regex(_TPL[(mode, form)])) for mode in ("oscillate", "cycleoffset", "pingpong", "cycle")
       for form in ("after", "before", "before_n", "old")]


def _parse_base(e):
    for mode, rx in _RX:
        if rx.match(e):
            return mode
    return None


def parse_loop(expr):
    """(loop mode, sentinel time in s or None for loops written before 0.2.3, number of cycles - 0:
    endless) of an expression written by `expression`, else (None, None, 0)."""
    e = (expr or "").strip()
    if not e.startswith("if("):
        return None, None, 0
    m = _COUNT_RX.match(e)
    if m:
        mode = _parse_base(m.group(1))
        if mode:
            return mode, float(m.group(2).strip("()")), int(m.group(3))
    m = _TAIL_RX.match(e)
    if m:
        mode = _parse_base(m.group(1))
        if mode:
            return mode, float(m.group(2).strip("()")), 0
    return _parse_base(e), None, 0


def parse_full(expr):
    """(loop mode, sentinel time in s or None) of an expression written by `expression`."""
    return parse_loop(expr)[:2]


def parse(expr):
    """Loop mode of an expression written by `expression`, else None."""
    return parse_full(expr)[0]


def mirror(frame, first, span):
    """Ping-pong: frame -> frame inside [first, first + span]."""
    u = math.fmod(math.fmod(frame - first, 2.0 * span) + 2.0 * span, 2.0 * span)
    return first + span - abs(u - span)
