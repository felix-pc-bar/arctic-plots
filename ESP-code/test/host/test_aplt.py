import unittest
from pathlib import Path

from host.aplt import (
    ApltFormatError,
    analyze_color_layers,
    parse_aplt,
    reorder_color_layers,
)


VALID = """\
version 1.0
dimensions 100 80
origin 197.5 345.9
goto 0 0
draw 100 0
penup
penswap blue
goto 0 80
draw 100 80
done
"""


class ApltParserTests(unittest.TestCase):
    def test_parses_metadata_and_commands(self):
        program = parse_aplt(VALID)
        self.assertEqual((program.width, program.height), (100.0, 80.0))
        self.assertEqual((program.origin_x, program.origin_y), (197.5, 345.9))
        self.assertEqual(program.instructions[-1].opcode, "done")
        self.assertEqual(program.instructions[4].wire_text, "draw 100 0")

    def test_motion_defaults_and_increased_limits(self):
        program = parse_aplt(VALID)
        self.assertEqual(
            (
                program.max_speed_mm_s,
                program.max_acceleration_mm_s2,
                program.max_jerk_mm_s3,
            ),
            (200.0, 500.0, 2000.0),
        )

        maximums = parse_aplt(
            VALID.replace(
                "origin 197.5 345.9\n",
                "origin 197.5 345.9\nmotion 200 500 2000\n",
            )
        )
        self.assertEqual(maximums.max_speed_mm_s, 200.0)
        self.assertEqual(maximums.max_acceleration_mm_s2, 500.0)
        self.assertEqual(maximums.max_jerk_mm_s3, 2000.0)

    def test_allows_comments_and_blank_lines(self):
        program = parse_aplt("# sketch\n\n" + VALID)
        self.assertEqual(len(program.instructions), 10)

    def test_rejects_draw_before_goto(self):
        content = VALID.replace("goto 0 0\n", "draw 0 0\n", 1)
        with self.assertRaisesRegex(ApltFormatError, "first operation must be goto"):
            parse_aplt(content)

    def test_rejects_out_of_canvas_point(self):
        content = VALID.replace("draw 100 0", "draw 101 0")
        with self.assertRaisesRegex(ApltFormatError, "outside the canvas"):
            parse_aplt(content)

    def test_requires_done_at_end(self):
        with self.assertRaisesRegex(ApltFormatError, "must end with done"):
            parse_aplt(VALID.replace("done\n", ""))

    def test_rejects_commands_after_done(self):
        with self.assertRaisesRegex(ApltFormatError, "follow done"):
            parse_aplt(VALID + "penup\n")

    def test_parses_motion_and_pen_servo_settings(self):
        program = parse_aplt(
            VALID.replace(
                "origin 197.5 345.9\n",
                "origin 197.5 345.9\n"
                "motion 6 12 50\n"
                "penconfig 18 92 90 500\n",
            )
        )

        self.assertEqual(
            (
                program.max_speed_mm_s,
                program.max_acceleration_mm_s2,
                program.max_jerk_mm_s3,
            ),
            (6.0, 12.0, 50.0),
        )
        self.assertEqual(
            (
                program.pen_up_angle,
                program.pen_down_angle,
                program.pen_slew_deg_s,
                program.pen_settle_ms,
            ),
            (18, 92, 90.0, 500),
        )

    def test_accepts_speed_above_previous_ceiling(self):
        content = VALID.replace(
            "origin 197.5 345.9\n",
            "origin 197.5 345.9\nmotion 201 12 50\n",
        )
        self.assertEqual(parse_aplt(content).max_speed_mm_s, 201)

    def test_100mm_stress_file_is_valid_and_exercises_multiple_pens(self):
        source = Path(__file__).parents[2] / "examples/stress-test-100mm.aplt"
        program = parse_aplt(source.read_text(encoding="utf-8"))
        expanded = reorder_color_layers(
            program,
            program.pen_order,
        )
        layer_labels = [layer.label for layer in analyze_color_layers(program)]
        draw_count = sum(
            instruction.opcode == "draw"
            for instruction in expanded.instructions
        )
        points = [
            instruction.arguments
            for instruction in program.instructions
            if instruction.opcode in ("goto", "draw")
        ]

        self.assertEqual((program.width, program.height), (100.0, 100.0))
        self.assertEqual(layer_labels, ["black", "blue", "red"])
        self.assertGreater(draw_count, 100)
        self.assertTrue(
            all(0 <= x <= 100 and 0 <= y <= 100 for x, y in points)
        )


if __name__ == "__main__":
    unittest.main()
