import unittest

from host.aplt import (
    ApltFormatError,
    analyze_color_layers,
    estimate_plot_duration,
    parse_aplt,
    reorder_color_layers,
    serialize_aplt,
)


SOURCE = """\
version 1.0
dimensions 100 80
origin 0 0
goto 0 0
draw 3 4
draw 6 4
penswap red
goto 10 10
draw 10 20
penup
goto 20 20
draw 23 24
done
"""


class ColorLayerTests(unittest.TestCase):
    def test_summarizes_color_strokes_and_lengths(self):
        layers = analyze_color_layers(parse_aplt(SOURCE))

        self.assertEqual([layer.label for layer in layers], ["black", "red"])
        self.assertEqual(layers[0].segment_count, 2)
        self.assertEqual(len(layers[0].strokes), 1)
        self.assertAlmostEqual(layers[0].distance_mm, 8.0)
        self.assertEqual(layers[1].segment_count, 2)
        self.assertEqual(len(layers[1].strokes), 2)
        self.assertAlmostEqual(layers[1].distance_mm, 15.0)

    def test_reorders_layers_and_starts_each_stroke_pen_up(self):
        program = reorder_color_layers(
            parse_aplt(SOURCE),
            ["red", "black"],
        )
        plot_ops = [instruction.wire_text for instruction in program.instructions[3:]]

        self.assertEqual(
            plot_ops,
            [
                "goto 10 10",
                "penswap red",
                "draw 10 20",
                "goto 20 20",
                "draw 23 24",
                "penswap black",
                "goto 0 0",
                "draw 3 4",
                "draw 6 4",
                "done",
            ],
        )

    def test_rejects_incomplete_color_order(self):
        with self.assertRaises(ValueError):
            reorder_color_layers(parse_aplt(SOURCE), ["red"])

    def test_expands_strokes_into_centered_offset_passes(self):
        program = parse_aplt(
            """\
version 1.0
dimensions 100 80
origin 0 0
goto 10 10
draw 20 10
done
"""
        )
        expanded = reorder_color_layers(program, ["black"], {"black": (3, 0.2)})
        layer = analyze_color_layers(expanded)[0]

        self.assertEqual(len(layer.strokes), 3)
        self.assertEqual(layer.segment_count, 3)
        self.assertEqual(
            [stroke[0][1] for stroke in layer.strokes],
            [9.8, 10.0, 10.2],
        )

    def test_rejects_offset_strokes_that_leave_the_page(self):
        program = parse_aplt(
            """\
version 1.0
dimensions 100 80
origin 0 0
goto 10 0
draw 20 0
done
"""
        )
        with self.assertRaisesRegex(ApltFormatError, "outside the page"):
            reorder_color_layers(program, ["black"], {"black": (3, 0.2)})

    def test_serializes_and_parses_sender_preferences(self):
        program = parse_aplt(SOURCE)
        text = serialize_aplt(
            program,
            pen_order=("red", "black"),
            preview_theme="dark",
            thickness_by_pen={"red": (3, 0.2), "black": (1, 0.2)},
        )
        restored = parse_aplt(text)

        self.assertEqual(restored.pen_order, ("red", "black"))
        self.assertEqual(restored.preview_theme, "dark")
        self.assertEqual(
            restored.thickness_by_pen,
            (("red", 3, 0.2), ("black", 1, 0.2)),
        )

    def test_motion_and_servo_settings_survive_serialization_and_estimate(self):
        program = parse_aplt(
            """\
version 1.0
dimensions 100 80
origin 0 0
motion 5 10 40
penconfig 20 80 120 400
goto 10 10
draw 20 10
done
"""
        )
        restored = parse_aplt(serialize_aplt(program))

        self.assertEqual(restored.max_speed_mm_s, 5.0)
        self.assertEqual(restored.max_acceleration_mm_s2, 10.0)
        self.assertEqual(restored.max_jerk_mm_s3, 40.0)
        self.assertEqual(restored.pen_slew_deg_s, 120.0)
        self.assertEqual(restored.pen_settle_ms, 400)
        self.assertGreater(estimate_plot_duration(restored), 2.0)


if __name__ == "__main__":
    unittest.main()
