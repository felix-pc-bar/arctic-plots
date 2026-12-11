"""Page placement and preflight in the firmware's left-anchor coordinate system."""

import json
import math
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .aplt import (
        analyze_color_layers,
        default_thickness_settings,
        move_duration,
        point_instruction,
        with_origin,
    )
else:
    from aplt import (
        analyze_color_layers,
        default_thickness_settings,
        move_duration,
        point_instruction,
        with_origin,
    )


# This file is also included by PolargraphConfig.h when building the firmware.
_limits_file = Path(__file__).resolve().parents[1] / "include" / "PlotterLimits.def"
_limits = {
    name: float(value)
    for name, value in re.findall(
        r"^PLOTTER_LIMIT\((\w+),\s*([^)]+)\)$", _limits_file.read_text(), re.MULTILINE
    )
}
ANCHOR = _limits["kAnchorSpacingMm"]
ORIGIN = (ANCHOR / 2, _limits["kOriginDepthMm"])
ADVISORY_DEPTH = _limits["kAdvisoryDepthMm"]
PAPERS = {
    "A4 portrait": (210, 297),
    "A4 landscape": (297, 210),
    "A3 portrait": (297, 420),
    "A3 landscape": (420, 297),
}
STEPS_PER_MM = (
    _limits["kFullStepsPerRevolution"]
    * _limits["kMicrostepsPerFullStep"]
    * _limits["kMotorCommandScale"]
    * _limits["kPayoutScale"]
    / (math.pi * _limits["kSpoolDiameterMm"])
)
STEP_RATE_WARNING = 800.0


@dataclass(frozen=True)
class Machine:
    # Absolute zero in ESP coordinates. Optional frame edges are relative to it.
    reference: tuple = ORIGIN
    edges: tuple | None = None  # left, top, right, bottom

    def __post_init__(self):
        if len(self.reference) != 2 or not all(map(math.isfinite, self.reference)):
            raise ValueError("Enter two finite coordinates for the reference.")
        if self.edges is not None:
            left, top, right, bottom = self.edges
            if (
                not all(map(math.isfinite, self.edges))
                or left >= right
                or top >= bottom
            ):
                raise ValueError(
                    "Frame edges must be finite, with left < right and top < bottom."
                )

    def frame(self):
        if self.edges is not None:
            x, y = self.reference
            l, t, r, b = self.edges
            return x + l, y + t, x + r, y + b

    @staticmethod
    def path():
        folder = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        return folder / "aplt-sender" / "machine.json"

    @classmethod
    def load(cls):
        try:
            data = json.loads(cls.path().read_text())
        except FileNotFoundError:
            return cls()
        if not isinstance(data, dict) or "reference" not in data or "edges" not in data:
            raise ValueError("Machine setup must specify a reference and frame edges.")
        edges = data["edges"]
        old = cls(tuple(data["reference"]), None if edges is None else tuple(edges))
        # Preserve the physical locations of frame edges saved in an older reference.
        frame = old.frame()
        if frame is None:
            return cls()
        x, y = ORIGIN
        return cls(ORIGIN, (frame[0] - x, frame[1] - y, frame[2] - x, frame[3] - y))

    def save(self):
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
            json.dump(asdict(self), file)
        os.replace(file.name, path)


def extent(program):
    points = [i.arguments for i in program.instructions if i.opcode in ("draw", "goto")]
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def default_paper(program):
    for label, size in PAPERS.items():
        if size == (program.width, program.height):
            return label
    return "A4 landscape" if program.width > program.height else "A4 portrait"


def artwork_extent(program):
    strokes = [
        stroke for layer in analyze_color_layers(program) for stroke in layer.strokes
    ]
    if strokes:
        xs, ys = zip(*(point for stroke in strokes for point in stroke))
        return min(xs), min(ys), max(xs), max(ys)
    return extent(program)


def fit_paper(program, paper, thickness=None):
    """Uniformly fit the move extent and rotate clockwise if that fits better."""
    width, height = PAPERS[paper]
    settings = default_thickness_settings(program) if thickness is None else thickness
    # Offset joins in _offset_join can extend four times the pass offset.
    margin = max(
        (2 * (passes - 1) * spacing for passes, spacing in settings.values()), default=0
    )
    if 2 * margin >= min(width, height):
        raise ValueError(
            "Pen passes are wider than the sheet. Reduce pass count or spacing."
        )
    left, top, right, bottom = artwork_extent(program)
    w, h = right - left, bottom - top
    rotate = (w > h and height > width) or (h > w and width > height)
    if rotate:
        w, h = h, w
    ratios = [
        room / span
        for room, span in ((width - 2 * margin, w), (height - 2 * margin, h))
        if span
    ]
    scale = min(ratios, default=1.0)
    x0, y0 = (width - scale * w) / 2, (height - scale * h) / 2
    origin_x, origin_y = ORIGIN[0] - width / 2, ORIGIN[1]
    if (
        (program.width, program.height, program.origin_x, program.origin_y)
        == (width, height, origin_x, origin_y)
        and not rotate
        and abs(x0 - left) < 1e-10
        and abs(y0 - top) < 1e-10
        and abs(scale - 1) < 1e-12
    ):
        return program
    instructions = list(program.instructions)
    instructions[1] = replace(
        instructions[1],
        arguments=(width, height),
        wire_text=f"dimensions {width} {height}",
    )
    for index, item in enumerate(instructions):
        if item.opcode in ("goto", "draw"):
            x, y = item.arguments
            dx, dy = (bottom - y, x - left) if rotate else (x - left, y - top)
            target = (
                min(width, max(0.0, x0 + scale * dx)),
                min(height, max(0.0, y0 + scale * dy)),
            )
            instructions[index] = point_instruction(
                item.opcode, target, item.source_line
            )
    placed = replace(
        program, instructions=tuple(instructions), width=float(width), height=float(height)
    )
    return with_origin(placed, origin_x, origin_y)


@dataclass(frozen=True)
class Placement:
    scale: float = 1.0
    dx: float = 0.0
    dy: float = 0.0

    def point(self, point):
        return self.dx + self.scale * point[0], self.dy + self.scale * point[1]

    def apply(self, program):
        instructions = tuple(
            point_instruction(item.opcode, self.point(item.arguments), item.source_line)
            if item.opcode in ("goto", "draw")
            else item
            for item in program.instructions
        )
        return replace(program, instructions=instructions, manual_placement=True)

    @classmethod
    def from_drag(cls, dx, dy, handle=None, anchor=None):
        if handle is None:
            return cls(dx=dx, dy=dy)
        # Project the pointer displacement onto the box diagonal. The opposite
        # corner stays fixed and the artwork keeps its original proportions.
        vx, vy = handle[0] - anchor[0], handle[1] - anchor[1]
        factor = 1 + (dx * vx + dy * vy) / (vx * vx + vy * vy)
        factor = max(0.001, factor)
        return cls(factor, anchor[0] * (1 - factor), anchor[1] * (1 - factor))


@dataclass(frozen=True)
class Issue:
    sequence: int
    opcode: str
    point: tuple  # page coordinates, including on the initial approach
    kind: str
    reason: str

    @property
    def blocking(self):
        return self.kind not in ("Motor speed", "Depth advisory")

    @property
    def label(self):
        if self.opcode == "source line":
            return f"Source line {self.sequence}"
        return f"Instruction {self.sequence + 1} ({self.opcode})"

    def description(self):
        x, y = self.point
        return f"{self.label} at page ({x:.2f}, {y:.2f}) mm — {self.kind.lower()} · {self.reason}"


def edge_violation(point, rect):
    x, y = point
    left, top, right, bottom = rect
    if left <= x <= right and top <= y <= bottom:
        return ""
    offsets = (
        (left - x, "left"),
        (x - right, "right"),
        (top - y, "top"),
        (y - bottom, "bottom"),
    )
    return ", ".join(
        f"{distance:.2f} mm past {edge} edge"
        for distance, edge in offsets
        if distance > 0
    )


def segment_issues(program, start, end, machine):
    """Check even pen-up approaches in ESP coordinates. The page only constrains targets."""
    frame = machine.frame()
    for p in (start, end) if start != end else (end,):
        if frame:
            outside = edge_violation(p, frame)
            if outside:
                yield (
                    p,
                    "Machine bounds",
                    f"Machine frame · {outside}. Move inside the frame.",
                )
        if p[1] > ADVISORY_DEPTH:
            yield (
                p,
                "Depth advisory",
                f"Pen is {p[1] - ADVISORY_DEPTH:.2f} mm below the recommended depth.",
            )
        # Allow a fraction of a step in the reported position at the top edge.
        if p[1] < ORIGIN[1] - (0.1 if p != end else 0.0):
            yield (
                p,
                "Machine bounds",
                f"Pen is {ORIGIN[1] - p[1]:.2f} mm above machine zero.",
            )

    dx, dy = end[0] - start[0], end[1] - start[1]
    distance = math.hypot(dx, dy)
    ux, uy = (dx / distance, dy / distance) if distance else (0.0, 0.0)
    if distance == 0:
        return
    duration = move_duration(program, distance)
    if 1.875 * distance / duration * STEPS_PER_MM <= STEP_RATE_WARNING:
        return

    # XY speed is monotonic on each half of the quintic time law. The signed
    # radial component of a straight path increases monotonically along it.
    # Their separate endpoint maxima bound cable speed throughout an interval,
    # including between the firmware's 32 preflight samples.
    def sample(u, anchor):
        fraction = u**3 * (10 - 15 * u + 6 * u * u)
        x, y = start[0] + fraction * dx, start[1] + fraction * dy
        radius = math.hypot(x - anchor, y)
        radial = abs((x - anchor) * ux + y * uy) / radius if radius else 1.0
        speed = 30 * u * u * (1 - u) ** 2 * distance / duration * STEPS_PER_MM
        return (x, y), radial, speed

    for anchor, side in ((0.0, "Left"), (ANCHOR, "Right")):
        middle = sample(0.5, anchor)
        intervals = [
            (0.0, 0.5, sample(0.0, anchor), middle),
            (0.5, 1.0, middle, sample(1.0, anchor)),
        ]
        while intervals:
            lo, hi, first, last = intervals.pop()
            if max(first[1], last[1]) * max(first[2], last[2]) <= STEP_RATE_WARNING:
                continue
            for point, radial, speed in (first, last):
                if radial * speed > STEP_RATE_WARNING:
                    yield (
                        point,
                        "Motor speed",
                        (
                            f"{side} motor needs {radial * speed:.1f} steps/s "
                            f"(advisory threshold {STEP_RATE_WARNING:g})."
                        ),
                    )
                    return
            u = (lo + hi) / 2
            midpoint = sample(u, anchor)
            if hi - lo < 1e-6:
                yield (
                    midpoint[0],
                    "Motor speed",
                    (
                        f"{side} motor reaches the {STEP_RATE_WARNING:g} steps/s advisory threshold. "
                        "Plotting is available."
                    ),
                )
                return
            intervals.extend(((lo, u, first, midpoint), (u, hi, midpoint, last)))


def preflight(program, machine, position=None):
    previous = None
    issues = []
    for seq, item in enumerate(program.instructions):
        if item.opcode not in ("goto", "draw"):
            continue
        x, y = item.arguments
        outside = edge_violation((x, y), (0, 0, program.width, program.height))
        if outside:
            issues.append(
                Issue(
                    seq,
                    item.opcode,
                    (x, y),
                    "Page bounds",
                    f"{outside}. Move or rotate the plot, or reduce pass spacing.",
                )
            )
        end = x + program.origin_x, y + program.origin_y
        if previous is None and position is not None:
            for point, kind, reason in segment_issues(program, position, end, machine):
                if point != end:
                    local = point[0] - program.origin_x, point[1] - program.origin_y
                    if point == position:
                        reason += " Jog the pen into the workspace before starting."
                    issues.append(Issue(seq, "approach", local, kind, reason))
        for point, kind, reason in segment_issues(
            program, previous or end, end, machine
        ):
            local = point[0] - program.origin_x, point[1] - program.origin_y
            issues.append(Issue(seq, item.opcode, local, kind, reason))
        previous = end
    return issues
