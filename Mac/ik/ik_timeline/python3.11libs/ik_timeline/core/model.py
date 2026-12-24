"""
Animation data model (pure Python - no Qt, no hou).

A key stores its tangents the way Cinema 4D shows them: as handle OFFSETS from the key
in (frames, value) space.  lt/lv = left handle (lt <= 0), rt/rv = right handle (rt >= 0).
The handle end points are exactly the cubic-bezier control points of the segments, which
is also how Houdini's bezier() works (verified in Houdini 21: max error 1e-12).
"""

SPLINE = "spline"
LINEAR = "linear"
STEP = "step"
OTHER = "other"          # a Houdini segment function we only display (ease(), spline(), ...)

MODE_CUSTOM = "custom"   # tangents are exactly what the user set
MODE_AUTO = "auto"       # tangents recomputed from the neighbours (C4D "Auto" presets)
MODE_HAUTO = "hauto"     # Houdini's own auto slope (isSlopeAuto) - preserved, Houdini recomputes it

EPS = 1e-9
FRAME_EPS = 1e-4
MIN_GAP = 0.01     # frames; Houdini silently merges keys closer than ~1e-3 frames (24 fps, more at higher fps)


class Key(object):
    __slots__ = ("frame", "value", "interp", "lt", "lv", "rt", "rv", "broken", "mode",
                 "in_value", "expr", "hflags")

    def __init__(self, frame, value, interp=SPLINE, lt=-1.0, lv=0.0, rt=1.0, rv=0.0, broken=False,
                 mode=MODE_AUTO, in_value=None, expr=None, hflags=None):
        self.frame = float(frame)
        self.value = float(value)
        self.interp = interp
        self.lt, self.lv, self.rt, self.rv = float(lt), float(lv), float(rt), float(rv)
        self.broken = bool(broken)
        self.mode = mode
        self.in_value = in_value      # Houdini-only value discontinuity, preserved untouched
        self.expr = expr              # original Houdini expression for OTHER segments
        self.hflags = hflags          # (out_auto, in_auto) of a Houdini auto-slope key (MODE_HAUTO)

    def arrive(self):
        """Value the curve arrives at (differs from `value` for Houdini value discontinuities)."""
        return self.value if self.in_value is None else self.in_value

    def copy(self):
        k = Key.__new__(Key)          # unrolled: called for every key on every drag step
        k.frame, k.value, k.interp = self.frame, self.value, self.interp
        k.lt, k.lv, k.rt, k.rv = self.lt, self.lv, self.rt, self.rv
        k.broken, k.mode, k.in_value, k.expr, k.hflags = self.broken, self.mode, self.in_value, self.expr, self.hflags
        return k

    # slopes in value per frame (0 for zero-length handles)
    def left_slope(self):
        return self.lv / self.lt if self.lt < -EPS else 0.0

    def right_slope(self):
        return self.rv / self.rt if self.rt > EPS else 0.0

    def __repr__(self):
        return "Key(f=%g v=%g %s L(%g,%g) R(%g,%g)%s %s)" % (
            self.frame, self.value, self.interp, self.lt, self.lv, self.rt, self.rv,
            " broken" if self.broken else "", self.mode)


class Channel(object):
    """One animated float parameter."""

    def __init__(self, cid, keys=None, label="", color="#cccccc", node_path="", parm_name="",
                 tuple_name="", comp_index=0, editable=True, extrap_before="hold", extrap_after="hold"):
        self.cid = cid
        self.keys = sorted(keys or [], key=lambda k: k.frame)
        self.label = label
        self.color = color
        self.node_path = node_path
        self.parm_name = parm_name
        self.tuple_name = tuple_name
        self.comp_index = comp_index
        self.editable = editable
        self.extrap_before = extrap_before
        self.extrap_after = extrap_after
        self.cycles_before = 0     # cycles of a repeating loop mode (C4D repetitions); 0 = endless
        self.cycles_after = 0
        self.samples = {}          # sample_key(k0, k1) -> [(frame, value)]: segments drawn from Houdini samples

    def sort(self):
        self.keys.sort(key=lambda k: k.frame)

    def index_at(self, frame, eps=FRAME_EPS):
        for i, k in enumerate(self.keys):
            if abs(k.frame - frame) <= eps:
                return i
        return -1

    def frames(self):
        return [k.frame for k in self.keys]

    def copy_keys(self):
        return [k.copy() for k in self.keys]

    def __repr__(self):
        return "Channel(%s, %d keys)" % (self.cid, len(self.keys))


def frame_key(frame):
    """Canonical rounding used for selection sets (frames are floats; an int rounds to itself,
    which compares and hashes equal to the float)."""
    return round(frame, 4)


def sample_key(k0, k1):
    """Houdini samples of a segment stay valid only while nothing that shapes it changes: both end
    keys' frames and values, the interpolation and, for a spline, the two handles (an edit that
    changes any of them must not keep drawing the old curve)."""
    shape = (round(k0.rt, 7), round(k0.rv, 7), round(k1.lt, 7), round(k1.lv, 7)) if k0.interp == SPLINE else ()
    return (frame_key(k0.frame), frame_key(k1.frame), round(k0.value, 9), round(k1.arrive(), 9), k0.interp,
            k0.expr) + shape
