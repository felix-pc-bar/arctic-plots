import queue
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from host.aplt import (
    parse_aplt,
    reorder_color_layers,
    serialize_aplt,
    with_origin,
)
from host.aplt_sender import (
    ManualControlWorker,
    SenderWorker,
    plot_digest,
    preview_transform,
    zoomed_preview_view,
)


PROGRAM = parse_aplt(
    """\
version 1.0
dimensions 10 10
origin 0 0
goto 0 0
draw 10 10
done
"""
)


class FakeConnection:
    def __init__(self, responses=()):
        self.responses = list(responses)
        self.writes = []

    def readline(self):
        if self.responses:
            return self.responses.pop(0)
        return b""

    def write(self, payload):
        self.writes.append(payload)
        return len(payload)


class SenderWorkerTests(unittest.TestCase):
    def make_worker(self, connection):
        worker = SenderWorker("fake-port", PROGRAM, queue.Queue(), queue.Queue())
        worker.connection = connection
        worker.expected_device_state = "BUSY"
        worker.expected_device_sequence = 3
        return worker

    def test_detects_device_restarted_with_unexpected_session_state(self):
        worker = self.make_worker(FakeConnection([b"PONG IDLE 0\n"]))

        with self.assertRaisesRegex(RuntimeError, "restarted or missed"):
            worker._wait_for("ACK 3", timeout=1)

    def test_ignores_duplicate_ready_from_startup_handshake(self):
        worker = self.make_worker(
            FakeConnection([b"READY APLT/3\n", b"STARTED\n"])
        )
        worker.expected_device_state = "READY"
        worker.expected_device_sequence = 0

        worker._wait_for("STARTED", timeout=1)

    def test_pings_and_reports_a_missing_device_response(self):
        worker = self.make_worker(FakeConnection())
        worker.last_device_response = time.monotonic() - 9
        worker.last_ping_sent = time.monotonic() - 9

        with self.assertRaisesRegex(TimeoutError, "connection may be lost"):
            worker._wait_for("ACK 3", timeout=1)

        self.assertIn(b"PING\n", worker.connection.writes)

    def test_detects_motion_that_stops_reporting_progress(self):
        worker = self.make_worker(FakeConnection([b"PONG BUSY 3 0\n"]))
        worker.motion_expected = True
        worker.last_motion_response = time.monotonic() - 16

        with self.assertRaisesRegex(TimeoutError, "stopped reporting motion progress"):
            worker._wait_for("ACK 3", timeout=1)

    def test_attaches_only_to_an_expected_instruction_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = SenderWorker(
                "fake-port",
                PROGRAM,
                queue.Queue(),
                queue.Queue(),
                Path(directory) / "checkpoint.json",
                {"session_id": 45, "next_sequence": 3},
                resume=True,
            )
            worker.connection = FakeConnection([b"ATTACHED READY 4\n"])

            next_sequence = worker._attach_to_session()

            self.assertEqual(next_sequence, 4)
            self.assertEqual(worker.expected_device_session, 45)
            self.assertEqual(worker.checkpoint["next_sequence"], 4)

    def test_waits_for_the_in_flight_instruction_before_resuming(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = SenderWorker(
                "fake-port",
                PROGRAM,
                queue.Queue(),
                queue.Queue(),
                Path(directory) / "checkpoint.json",
                {"session_id": 45, "next_sequence": 3},
                resume=True,
            )
            worker.connection = FakeConnection(
                [
                    b"ATTACHED BUSY 3\n",
                    b"MOTION 3 100.0\n",
                    b"ACK 3\n",
                ]
            )

            next_sequence = worker._attach_to_session()

            self.assertEqual(next_sequence, 4)
            self.assertEqual(worker.checkpoint["next_sequence"], 4)

    def test_refuses_to_attach_when_device_advanced_beyond_one_instruction(self):
        worker = SenderWorker(
            "fake-port",
            PROGRAM,
            queue.Queue(),
            queue.Queue(),
            checkpoint={"session_id": 45, "next_sequence": 1},
            resume=True,
        )
        worker.connection = FakeConnection([b"ATTACHED READY 3\n"])

        with self.assertRaisesRegex(RuntimeError, "does not match"):
            worker._attach_to_session()

    def test_plot_fingerprint_ignores_preview_but_includes_motion_settings(self):
        dark_preview = replace(PROGRAM, preview_theme="dark")
        slower_plot = replace(PROGRAM, max_speed_mm_s=5.0)
        shifted_origin = replace(PROGRAM, origin_x=1.0)

        self.assertEqual(plot_digest(PROGRAM), plot_digest(dark_preview))
        self.assertNotEqual(plot_digest(PROGRAM), plot_digest(slower_plot))
        self.assertNotEqual(plot_digest(PROGRAM), plot_digest(shifted_origin))

    def test_manual_jog_waits_for_confirmed_position(self):
        events = queue.Queue()
        worker = ManualControlWorker("fake-port", events)
        worker.connection = FakeConnection(
            [b"JOGGING\n", b"JOGGED 1.25 -2.5\n"]
        )

        worker._execute(("JOG", 1.25, -2.5))

        self.assertEqual(worker.connection.writes, [b"JOG 1.25 -2.5\n"])
        event, payload = events.get_nowait()
        self.assertEqual(event, "manual_position")
        self.assertEqual(payload[1:], ((1.25, -2.5), "jog"))

    def test_calibration_sets_origin_on_the_device(self):
        events = queue.Queue()
        worker = ManualControlWorker("fake-port", events)
        worker.connection = FakeConnection([b"CALIBRATED 245 320\n"])

        worker._execute(("SET_ORIGIN",))

        self.assertEqual(worker.connection.writes, [b"SET_ORIGIN\n"])
        event, payload = events.get_nowait()
        self.assertEqual(event, "manual_position")
        self.assertEqual(payload[1:], ((245, 320), "calibrated"))

    def test_uncalibrated_jog_completes_without_showing_a_fictitious_position(self):
        events = queue.Queue()
        worker = ManualControlWorker("fake-port", events)
        worker.connection = FakeConnection([b"JOGGING\n", b"UNCALIBRATED\n"])
        worker._execute(("JOG", 0, 5))
        self.assertEqual(events.get_nowait()[1][1:], (None, "jog"))

    def test_reset_requires_calibration_before_config_or_start(self):
        worker = self.make_worker(FakeConnection([b"UNCALIBRATED\n"]))
        self.assertFalse(worker._preflight_from_pen())
        self.assertEqual(worker.connection.writes, [b"POSITION\n"])
        self.assertEqual(worker.events.get_nowait(), ("calibration_required", None))

    def test_manual_position_parser_rejects_non_finite_coordinates(self):
        with self.assertRaisesRegex(RuntimeError, "invalid position"):
            ManualControlWorker._parse_position("POSITION nan 1", "POSITION")

    def test_origin_update_changes_streamed_aplt_metadata(self):
        program = parse_aplt(
            """\
version 1.0
dimensions 10 10
origin 0 0
goto 0 0
penswap black
draw 10 10
done
"""
        )
        updated = with_origin(program, 12.5, -4.0)
        plotted = reorder_color_layers(updated, ["black"])
        saved = parse_aplt(serialize_aplt(plotted))

        self.assertEqual((updated.origin_x, updated.origin_y), (12.5, -4.0))
        self.assertEqual(plotted.instructions[2].wire_text, "origin 12.5 -4")
        self.assertEqual((saved.origin_x, saved.origin_y), (12.5, -4.0))

    def test_preview_zoom_keeps_the_pointer_anchor_fixed(self):
        canvas_width, canvas_height = 800, 600
        page_width, page_height = 100, 80
        anchor_x, anchor_y = 350, 260
        zoom, pan_x, pan_y = 1.0, 0.0, 0.0
        scale, left, top = preview_transform(
            canvas_width,
            canvas_height,
            page_width,
            page_height,
            zoom,
            pan_x,
            pan_y,
        )
        page_anchor = ((anchor_x - left) / scale, (anchor_y - top) / scale)

        new_view = zoomed_preview_view(
            canvas_width,
            canvas_height,
            page_width,
            page_height,
            zoom,
            pan_x,
            pan_y,
            anchor_x,
            anchor_y,
            1.15,
        )
        new_scale, new_left, new_top = preview_transform(
            canvas_width,
            canvas_height,
            page_width,
            page_height,
            *new_view,
        )

        self.assertAlmostEqual(new_left + page_anchor[0] * new_scale, anchor_x)
        self.assertAlmostEqual(new_top + page_anchor[1] * new_scale, anchor_y)


if __name__ == "__main__":
    unittest.main()
