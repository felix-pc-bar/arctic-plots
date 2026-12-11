"""Parser and lightweight model for APLT version 1 files."""

from dataclasses import dataclass, replace
import math
import re


_LABEL = re.compile(r"^[A-Za-z0-9_.-]{1,31}$")
_NUMBER = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


class ApltFormatError(ValueError):
    pass


@dataclass(frozen=True)
class Instruction:
    opcode: str
    arguments: tuple
    wire_text: str
    source_line: int


@dataclass(frozen=True)
class Program:
    width: float
    height: float
    origin_x: float
    origin_y: float
    instructions: tuple
    pen_order: tuple = ()
    preview_theme: str = "light"
    thickness_by_pen: tuple = ()
    max_speed_mm_s: float = 200.0
    max_acceleration_mm_s2: float = 500.0
    max_jerk_mm_s3: float = 2000.0
    pen_up_angle: int = 20
    pen_down_angle: int = 80
    pen_slew_deg_s: float = 180.0
    pen_settle_ms: int = 250
    manual_placement: bool = False


def with_origin(program, origin_x, origin_y):
    if not math.isfinite(origin_x) or not math.isfinite(origin_y):
        raise ApltFormatError("canvas origin coordinates must be finite")
    if (
        len(program.instructions) < 3
        or tuple(item.opcode for item in program.instructions[:3])
        != ("version", "dimensions", "origin")
    ):
        raise ApltFormatError("program is missing its APLT metadata header")

    previous = program.instructions[2]
    x_text, y_text = format(origin_x, ".15g"), format(origin_y, ".15g")
    origin_x, origin_y = float(x_text), float(y_text)
    origin = Instruction(
        "origin",
        (origin_x, origin_y),
        f"origin {x_text} {y_text}",
        previous.source_line,
    )
    instructions = program.instructions[:2] + (origin,) + program.instructions[3:]
    return replace(
        program,
        origin_x=origin_x,
        origin_y=origin_y,
        instructions=instructions,
    )


@dataclass(frozen=True)
class ColorLayer:
    label: str
    strokes: tuple
    segment_count: int
    distance_mm: float


DEFAULT_PASS_SPACING_MM = 0.2
MAX_THICKNESS_PASSES = 32
DEFAULT_MOTION_SETTINGS = (200.0, 500.0, 2000.0)
DEFAULT_PEN_SETTINGS = (20, 80, 180.0, 250)


def _number(token, line_number, description):
    if not _NUMBER.fullmatch(token):
        raise ApltFormatError(
            f"line {line_number}: invalid {description}: {token!r}"
        )
    try:
        value = float(token)
    except ValueError as exc:
        raise ApltFormatError(
            f"line {line_number}: invalid {description}: {token!r}"
        ) from exc
    if not math.isfinite(value):
        raise ApltFormatError(
            f"line {line_number}: {description} must be finite"
        )
    return value


def parse_aplt(text, *, allow_outside_page=False):
    """Parse and validate a complete APLT v1 document before sending it."""
    meaningful = []
    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if line:
            if len(line) > 150:
                raise ApltFormatError(
                    f"line {line_number}: instruction exceeds 150 characters"
                )
            meaningful.append((line_number, line))

    if len(meaningful) < 5:
        raise ApltFormatError("file is incomplete; expected metadata and done")

    def metadata(index, name, count):
        line_number, line = meaningful[index]
        fields = line.split()
        if len(fields) != count + 1 or fields[0] != name:
            raise ApltFormatError(
                f"line {line_number}: expected '{name}' and {count} value(s)"
            )
        return line_number, fields[1:]

    version_line, version_fields = metadata(0, "version", 1)
    if _number(version_fields[0], version_line, "version") != 1.0:
        raise ApltFormatError(f"line {version_line}: only APLT version 1.0 is supported")

    dimensions_line, dimensions = metadata(1, "dimensions", 2)
    width = _number(dimensions[0], dimensions_line, "canvas width")
    height = _number(dimensions[1], dimensions_line, "canvas height")
    if width <= 0.0 or height <= 0.0:
        raise ApltFormatError(f"line {dimensions_line}: canvas dimensions must be positive")

    origin_line, origin = metadata(2, "origin", 2)
    origin_x = _number(origin[0], origin_line, "canvas origin X")
    origin_y = _number(origin[1], origin_line, "canvas origin Y")

    requested_pen_order = []
    pen_order_seen = False
    preview_theme = "light"
    preview_seen = False
    manual_placement = False
    thickness_by_pen = {}
    motion_settings = DEFAULT_MOTION_SETTINGS
    pen_settings = DEFAULT_PEN_SETTINGS
    motion_seen = False
    pen_settings_seen = False
    operation_start = 3
    while operation_start < len(meaningful):
        line_number, line = meaningful[operation_start]
        fields = line.split()
        directive = fields[0]
        if directive == "penorder":
            if len(fields) != 2 or not _LABEL.fullmatch(fields[1]):
                raise ApltFormatError(
                    f"line {line_number}: penorder requires one pen label"
                )
            if fields[1] in requested_pen_order:
                raise ApltFormatError(
                    f"line {line_number}: duplicate pen in penorder: {fields[1]}"
                )
            requested_pen_order.append(fields[1])
            pen_order_seen = True
        elif directive == "placement":
            if fields != ["placement", "manual"] or manual_placement:
                raise ApltFormatError(f"line {line_number}: expected a single 'placement manual'")
            manual_placement = True
        elif directive == "preview":
            if len(fields) != 2 or fields[1] not in ("light", "dark"):
                raise ApltFormatError(
                    f"line {line_number}: preview must be 'light' or 'dark'"
                )
            if preview_seen:
                raise ApltFormatError(f"line {line_number}: duplicate preview directive")
            preview_theme = fields[1]
            preview_seen = True
        elif directive == "thickness":
            if len(fields) != 4 or not _LABEL.fullmatch(fields[1]):
                raise ApltFormatError(
                    f"line {line_number}: thickness requires pen, pass count, and offset mm"
                )
            if fields[1] in thickness_by_pen:
                raise ApltFormatError(
                    f"line {line_number}: duplicate thickness directive for {fields[1]}"
                )
            if not fields[2].isascii() or not fields[2].isdigit():
                raise ApltFormatError(
                    f"line {line_number}: thickness pass count must be an integer"
                )
            passes = int(fields[2])
            if not 1 <= passes <= MAX_THICKNESS_PASSES:
                raise ApltFormatError(
                    f"line {line_number}: thickness pass count must be between 1 "
                    f"and {MAX_THICKNESS_PASSES}"
                )
            spacing = _number(fields[3], line_number, "pass offset")
            if spacing <= 0.0:
                raise ApltFormatError(
                    f"line {line_number}: pass offset must be positive"
                )
            thickness_by_pen[fields[1]] = (passes, spacing)
        elif directive == "motion":
            if len(fields) != 4 or motion_seen:
                raise ApltFormatError(
                    f"line {line_number}: motion requires speed, acceleration, and jerk once"
                )
            motion_settings = tuple(
                _number(token, line_number, "motion setting")
                for token in fields[1:]
            )
            if motion_settings[0] < 0.1:
                raise ApltFormatError(f"line {line_number}: speed must be at least 0.1 mm/s")
            if not (0.1 <= motion_settings[1] <= 500.0):
                raise ApltFormatError(
                    f"line {line_number}: acceleration must be 0.1-500 mm/s^2"
                )
            if not (0.1 <= motion_settings[2] <= 2000.0):
                raise ApltFormatError(f"line {line_number}: jerk must be 0.1-2000 mm/s^3")
            motion_seen = True
        elif directive == "penconfig":
            if len(fields) != 5 or pen_settings_seen:
                raise ApltFormatError(
                    f"line {line_number}: penconfig requires up, down, slew, and settle once"
                )
            values = tuple(
                _number(token, line_number, "pen setting")
                for token in fields[1:]
            )
            up_angle, down_angle, slew, settle = values
            if (
                not up_angle.is_integer()
                or not down_angle.is_integer()
                or not 0 <= up_angle <= 180
                or not 0 <= down_angle <= 180
                or up_angle == down_angle
                or not 20 <= slew <= 360
                or not settle.is_integer()
                or not 0 <= settle <= 3000
            ):
                raise ApltFormatError(
                    f"line {line_number}: pen angles, slew, or settle time are out of range"
                )
            pen_settings = (
                int(up_angle),
                int(down_angle),
                slew,
                int(settle),
            )
            pen_settings_seen = True
        else:
            break
        operation_start += 1

    instructions = [
        Instruction("version", (1.0,), " ".join(meaningful[0][1].split()), version_line),
        Instruction(
            "dimensions",
            (width, height),
            " ".join(meaningful[1][1].split()),
            dimensions_line,
        ),
        Instruction(
            "origin",
            (origin_x, origin_y),
            " ".join(meaningful[2][1].split()),
            origin_line,
        ),
    ]
    current = None
    first_plot_operation = True
    done_seen = False
    for line_number, line in meaningful[operation_start:]:
        fields = line.split()
        opcode = fields[0]
        if done_seen:
            raise ApltFormatError(f"line {line_number}: no instructions may follow done")
        if first_plot_operation and opcode != "goto":
            raise ApltFormatError(f"line {line_number}: first operation must be goto")

        if opcode in ("goto", "draw"):
            if len(fields) != 3:
                raise ApltFormatError(f"line {line_number}: {opcode} requires X and Y")
            x = _number(fields[1], line_number, "X coordinate")
            y = _number(fields[2], line_number, "Y coordinate")
            if not allow_outside_page and not (0.0 <= x <= width and 0.0 <= y <= height):
                raise ApltFormatError(
                    f"line {line_number}: point ({x:g}, {y:g}) is outside the canvas"
                )
            if opcode == "draw" and current is None:
                raise ApltFormatError(f"line {line_number}: first position must be set with goto")
            current = (x, y)
            arguments = (x, y)
        elif opcode == "penup":
            if len(fields) != 1:
                raise ApltFormatError(f"line {line_number}: penup takes no parameters")
            arguments = ()
        elif opcode == "penswap":
            if len(fields) != 2 or not _LABEL.fullmatch(fields[1]):
                raise ApltFormatError(
                    f"line {line_number}: penswap needs one label (letters, digits, _, ., -)"
                )
            arguments = (fields[1],)
        elif opcode == "done":
            if len(fields) != 1:
                raise ApltFormatError(f"line {line_number}: done takes no parameters")
            if current is None:
                raise ApltFormatError(f"line {line_number}: program must begin with goto")
            arguments = ()
            done_seen = True
        else:
            raise ApltFormatError(f"line {line_number}: unknown instruction {opcode!r}")

        first_plot_operation = False

        instructions.append(
            Instruction(opcode, arguments, " ".join(fields), line_number)
        )

    if not done_seen:
        raise ApltFormatError("file must end with done")

    parsed_program = Program(
        width,
        height,
        origin_x,
        origin_y,
        tuple(instructions),
        preview_theme=preview_theme,
        thickness_by_pen=tuple(
            (label, passes, spacing)
            for label, (passes, spacing) in thickness_by_pen.items()
        ),
    )
    layers = analyze_color_layers(parsed_program)
    available_labels = {layer.label for layer in layers}
    if pen_order_seen:
        if (
            len(requested_pen_order) != len(available_labels)
            or set(requested_pen_order) != available_labels
        ):
            raise ApltFormatError(
                "penorder must list each pen label in the plot exactly once"
            )
        pen_order = tuple(requested_pen_order)
    else:
        pen_order = tuple(layer.label for layer in layers)
    unknown_thickness_labels = set(thickness_by_pen) - available_labels
    if unknown_thickness_labels:
        label = sorted(unknown_thickness_labels)[0]
        raise ApltFormatError(f"thickness refers to an unused pen label: {label}")
    return Program(
        width,
        height,
        origin_x,
        origin_y,
        tuple(instructions),
        pen_order=pen_order,
        manual_placement=manual_placement,
        preview_theme=preview_theme,
        thickness_by_pen=parsed_program.thickness_by_pen,
        max_speed_mm_s=motion_settings[0],
        max_acceleration_mm_s2=motion_settings[1],
        max_jerk_mm_s3=motion_settings[2],
        pen_up_angle=pen_settings[0],
        pen_down_angle=pen_settings[1],
        pen_slew_deg_s=pen_settings[2],
        pen_settle_ms=pen_settings[3],
    )


def analyze_color_layers(program):
    """Summarize drawn strokes grouped by the active pen label."""
    layer_data = {}
    layer_order = []
    current_color = "black"
    current_position = None
    current_stroke = None

    def ensure_layer(label):
        if label not in layer_data:
            layer_data[label] = {
                "strokes": [],
                "segment_count": 0,
                "distance_mm": 0.0,
            }
            layer_order.append(label)
        return layer_data[label]

    def finish_stroke():
        nonlocal current_stroke
        if current_stroke is not None and len(current_stroke) > 1:
            ensure_layer(current_color)["strokes"].append(tuple(current_stroke))
        current_stroke = None

    for instruction in program.instructions[3:]:
        if instruction.opcode == "goto":
            finish_stroke()
            current_position = instruction.arguments
        elif instruction.opcode == "penup":
            finish_stroke()
        elif instruction.opcode == "penswap":
            finish_stroke()
            current_color = instruction.arguments[0]
            ensure_layer(current_color)
        elif instruction.opcode == "draw":
            target = instruction.arguments
            layer = ensure_layer(current_color)
            if current_stroke is None:
                current_stroke = [current_position]
            current_stroke.append(target)
            layer["segment_count"] += 1
            layer["distance_mm"] += math.hypot(
                target[0] - current_position[0],
                target[1] - current_position[1],
            )
            current_position = target
        elif instruction.opcode == "done":
            finish_stroke()

    return tuple(
        ColorLayer(
            label=label,
            strokes=tuple(layer_data[label]["strokes"]),
            segment_count=layer_data[label]["segment_count"],
            distance_mm=layer_data[label]["distance_mm"],
        )
        for label in layer_order
    )


def default_thickness_settings(program):
    settings = {
        label: (passes, spacing)
        for label, passes, spacing in program.thickness_by_pen
    }
    return {
        layer.label: settings.get(
            layer.label, (1, DEFAULT_PASS_SPACING_MM)
        )
        for layer in analyze_color_layers(program)
    }


def _unit_direction(start, end):
    distance = math.hypot(end[0] - start[0], end[1] - start[1])
    return ((end[0] - start[0]) / distance, (end[1] - start[1]) / distance)


def _offset_join(point, incoming, outgoing, offset):
    incoming_normal = (-incoming[1], incoming[0])
    outgoing_normal = (-outgoing[1], outgoing[0])
    denominator = 1.0 + incoming[0] * outgoing[0] + incoming[1] * outgoing[1]
    if denominator <= 1e-8:
        return (
            (
                point[0] + incoming_normal[0] * offset,
                point[1] + incoming_normal[1] * offset,
            ),
            (
                point[0] + outgoing_normal[0] * offset,
                point[1] + outgoing_normal[1] * offset,
            ),
        )

    scale = offset / denominator
    miter = (
        (incoming_normal[0] + outgoing_normal[0]) * scale,
        (incoming_normal[1] + outgoing_normal[1]) * scale,
    )
    if math.hypot(*miter) > abs(offset) * 4.0:
        return (
            (
                point[0] + incoming_normal[0] * offset,
                point[1] + incoming_normal[1] * offset,
            ),
            (
                point[0] + outgoing_normal[0] * offset,
                point[1] + outgoing_normal[1] * offset,
            ),
        )
    return ((point[0] + miter[0], point[1] + miter[1]),)


def _offset_stroke(stroke, offset):
    if offset == 0.0:
        return tuple(stroke)

    points = [stroke[0]]
    for point in stroke[1:]:
        if point != points[-1]:
            points.append(point)
    if len(points) < 2:
        return tuple(points)

    closed = len(points) > 3 and points[0] == points[-1]
    if closed:
        vertices = points[:-1]
        if len(vertices) < 3:
            closed = False

    if closed:
        directions = [
            _unit_direction(vertices[index], vertices[(index + 1) % len(vertices)])
            for index in range(len(vertices))
        ]
        result = []
        for index, point in enumerate(vertices):
            joins = _offset_join(
                point,
                directions[index - 1],
                directions[index],
                offset,
            )
            result.extend(joins)
        result.append(result[0])
        return tuple(result)

    directions = [
        _unit_direction(start, end)
        for start, end in zip(points, points[1:])
    ]
    result = [
        (
            points[0][0] - directions[0][1] * offset,
            points[0][1] + directions[0][0] * offset,
        )
    ]
    for index in range(1, len(points) - 1):
        result.extend(
            _offset_join(
                points[index],
                directions[index - 1],
                directions[index],
                offset,
            )
        )
    result.append(
        (
            points[-1][0] - directions[-1][1] * offset,
            points[-1][1] + directions[-1][0] * offset,
        )
    )
    return tuple(result)


def point_instruction(opcode, point, source_line=0):
    x, y = (format(value, ".15g") for value in point)
    return Instruction(opcode, (float(x), float(y)), f"{opcode} {x} {y}", source_line)


def reorder_color_layers(
    program, ordered_labels, thickness_by_pen=None, *, allow_outside_page=False
):
    """Build grouped pen paths, expanding strokes into centered offset passes."""
    layers = {layer.label: layer for layer in analyze_color_layers(program)}
    if len(ordered_labels) != len(layers) or set(ordered_labels) != set(layers):
        raise ApltFormatError("color order must contain each pen label exactly once")

    ordered_layers = [layers[label] for label in ordered_labels]
    settings = default_thickness_settings(program)
    if thickness_by_pen is not None:
        unknown_labels = set(thickness_by_pen) - set(layers)
        if unknown_labels:
            raise ApltFormatError(
                f"thickness refers to an unused pen label: {sorted(unknown_labels)[0]}"
            )
        settings.update(thickness_by_pen)

    instructions = list(program.instructions[:3])

    def offset_strokes(layer):
        passes, spacing = settings[layer.label]
        if (
            not isinstance(passes, int)
            or isinstance(passes, bool)
            or not 1 <= passes <= MAX_THICKNESS_PASSES
            or not math.isfinite(spacing)
            or spacing <= 0.0
        ):
            raise ApltFormatError(f"invalid thickness settings for pen {layer.label}")
        offsets = tuple(
            (index - (passes - 1) / 2.0) * spacing for index in range(passes)
        )
        result = []
        for stroke in layer.strokes:
            for offset in offsets:
                path = _offset_stroke(stroke, offset)
                bounded_path = []
                for x, y in path:
                    if not math.isfinite(x) or not math.isfinite(y):
                        raise ApltFormatError(
                            f"non-finite offset for pen {layer.label}"
                        )
                    if (
                        -1e-9 <= x <= program.width + 1e-9
                        and -1e-9 <= y <= program.height + 1e-9
                    ):
                        x = min(max(x, 0.0), program.width)
                        y = min(max(y, 0.0), program.height)
                    elif not allow_outside_page:
                        raise ApltFormatError(
                            f"thickness for pen {layer.label} moves a stroke outside "
                            "the page; reduce the offset or add a margin"
                        )
                    bounded_path.append((x, y))
                result.append(tuple(bounded_path))
        return result

    drawn_layers = [
        (layer, offset_strokes(layer))
        for layer in ordered_layers
        if layer.strokes
    ]
    if not drawn_layers:
        return Program(
            program.width,
            program.height,
            program.origin_x,
            program.origin_y,
            program.instructions,
            pen_order=tuple(ordered_labels),
            manual_placement=program.manual_placement,
            preview_theme=program.preview_theme,
            thickness_by_pen=tuple(
                (label, *settings[label]) for label in ordered_labels
            ),
            max_speed_mm_s=program.max_speed_mm_s,
            max_acceleration_mm_s2=program.max_acceleration_mm_s2,
            max_jerk_mm_s3=program.max_jerk_mm_s3,
            pen_up_angle=program.pen_up_angle,
            pen_down_angle=program.pen_down_angle,
            pen_slew_deg_s=program.pen_slew_deg_s,
            pen_settle_ms=program.pen_settle_ms,
        )

    for layer_index, (layer, strokes) in enumerate(drawn_layers):
        if layer_index == 0:
            instructions.append(point_instruction("goto", strokes[0][0]))
        instructions.append(
            Instruction("penswap", (layer.label,), f"penswap {layer.label}", 0)
        )
        for stroke_index, stroke in enumerate(strokes):
            if layer_index != 0 or stroke_index != 0:
                instructions.append(point_instruction("goto", stroke[0]))
            for point in stroke[1:]:
                instructions.append(point_instruction("draw", point))

    done = next(
        instruction for instruction in reversed(program.instructions)
        if instruction.opcode == "done"
    )
    instructions.append(done)
    return Program(
        width=program.width,
        height=program.height,
        origin_x=program.origin_x,
        origin_y=program.origin_y,
        instructions=tuple(instructions),
        pen_order=tuple(ordered_labels),
        manual_placement=program.manual_placement,
        preview_theme=program.preview_theme,
        thickness_by_pen=tuple(
            (label, *settings[label]) for label in ordered_labels
        ),
        max_speed_mm_s=program.max_speed_mm_s,
        max_acceleration_mm_s2=program.max_acceleration_mm_s2,
        max_jerk_mm_s3=program.max_jerk_mm_s3,
        pen_up_angle=program.pen_up_angle,
        pen_down_angle=program.pen_down_angle,
        pen_slew_deg_s=program.pen_slew_deg_s,
        pen_settle_ms=program.pen_settle_ms,
    )


def serialize_aplt(program, pen_order=None, preview_theme=None, thickness_by_pen=None):
    """Serialize a program and its sender preferences as canonical APLT text."""
    layers = analyze_color_layers(program)
    available_labels = {layer.label for layer in layers}
    order = tuple(pen_order if pen_order is not None else program.pen_order)
    if not order:
        order = tuple(layer.label for layer in layers)
    if len(order) != len(available_labels) or set(order) != available_labels:
        raise ApltFormatError("pen order must contain each pen label exactly once")

    theme = preview_theme if preview_theme is not None else program.preview_theme
    if theme not in ("light", "dark"):
        raise ApltFormatError("preview theme must be 'light' or 'dark'")

    settings = default_thickness_settings(program)
    if thickness_by_pen is not None:
        unknown_labels = set(thickness_by_pen) - available_labels
        if unknown_labels:
            raise ApltFormatError(
                f"thickness refers to an unused pen label: {sorted(unknown_labels)[0]}"
            )
        settings.update(thickness_by_pen)

    lines = [instruction.wire_text for instruction in program.instructions[:3]]
    if program.manual_placement:
        lines.append("placement manual")
    lines.extend(f"penorder {label}" for label in order)
    lines.append(f"preview {theme}")
    for label in order:
        passes, spacing = settings[label]
        if (
            not isinstance(passes, int)
            or isinstance(passes, bool)
            or not 1 <= passes <= MAX_THICKNESS_PASSES
            or not math.isfinite(spacing)
            or spacing <= 0.0
        ):
            raise ApltFormatError(f"invalid thickness settings for pen {label}")
        lines.append(f"thickness {label} {passes} {format(spacing, '.15g')}")
    if not (
        math.isfinite(program.max_speed_mm_s) and 0.1 <= program.max_speed_mm_s
        and 0.1 <= program.max_acceleration_mm_s2 <= 500.0
        and 0.1 <= program.max_jerk_mm_s3 <= 2000.0
    ):
        raise ApltFormatError("motion settings exceed firmware safety limits")
    if (
        not 0 <= program.pen_up_angle <= 180
        or not 0 <= program.pen_down_angle <= 180
        or program.pen_up_angle == program.pen_down_angle
        or not 20 <= program.pen_slew_deg_s <= 360
        or not 0 <= program.pen_settle_ms <= 3000
    ):
        raise ApltFormatError("pen settings exceed firmware safety limits")
    lines.append(
        "motion "
        f"{format(program.max_speed_mm_s, '.15g')} "
        f"{format(program.max_acceleration_mm_s2, '.15g')} "
        f"{format(program.max_jerk_mm_s3, '.15g')}"
    )
    lines.append(
        f"penconfig {program.pen_up_angle} {program.pen_down_angle} "
        f"{format(program.pen_slew_deg_s, '.15g')} {program.pen_settle_ms}"
    )
    lines.extend(
        instruction.wire_text for instruction in program.instructions[3:]
    )
    return "\n".join(lines) + "\n"


def move_duration(program, distance):
    """Duration of the firmware's rest-to-rest quintic trajectory in seconds."""
    return max(
        1.875 * distance / program.max_speed_mm_s,
        math.sqrt(5.773502691896258 * distance / program.max_acceleration_mm_s2),
        math.cbrt(60.0 * distance / program.max_jerk_mm_s3),
    )


def estimate_instruction_durations(program):
    """Estimate per-instruction motion and servo time; user waits are excluded."""
    position = None
    pen_down = False
    durations = [0.0] * len(program.instructions)
    servo_transition = (
        abs(program.pen_down_angle - program.pen_up_angle)
        / program.pen_slew_deg_s
        + program.pen_settle_ms / 1000.0
    )
    for index, instruction in enumerate(program.instructions[3:], start=3):
        if instruction.opcode in ("goto", "draw"):
            target = instruction.arguments
            if position is not None:
                distance = math.hypot(
                    target[0] - position[0], target[1] - position[1]
                )
                if distance:
                    durations[index] += move_duration(program, distance)
            target_pen_down = instruction.opcode == "draw"
            if target_pen_down != pen_down:
                durations[index] += servo_transition
                pen_down = target_pen_down
            position = target
        elif instruction.opcode == "penup" and pen_down:
            durations[index] += servo_transition
            pen_down = False
        elif instruction.opcode in ("penswap", "done") and pen_down:
            durations[index] += servo_transition
            pen_down = False
    return tuple(durations)


def estimate_plot_duration(program):
    """Estimate motion and configured servo time; user waits are excluded."""
    return sum(estimate_instruction_durations(program))
