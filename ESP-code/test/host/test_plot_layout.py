import math
import os
import queue
import tempfile
import tkinter as tk
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from host.aplt import parse_aplt, reorder_color_layers, serialize_aplt, with_origin
from host.aplt_sender import ApltSender, SenderWorker, plot_digest
from host.plot_layout import Machine, extent, fit_paper, preflight


def program(moves, *, origin="100 400", size="200 200", speed=5):
    return parse_aplt(
        f"version 1.0\ndimensions {size}\norigin {origin}\nmotion {speed} 500 2000\n"
        + moves
        + "\ndone\n",
        allow_outside_page=True,
    )


class GeometryTests(unittest.TestCase):
    def test_top_limit_and_depth_advisory(self):
        for y in (320, 740, 800):
            self.assertFalse(
                preflight(program("goto 0 0", origin=f"245 {y}"), Machine())
            )
        (below,) = preflight(program("goto 0 0", origin="245 805"), Machine())
        self.assertFalse(below.blocking)
        (above,) = preflight(program("goto 0 0", origin="245 319.99"), Machine())
        self.assertTrue(above.blocking)

    def test_initial_approach_only_uses_machine_bounds(self):
        p = program("goto 0 0", origin="245 320")
        self.assertFalse(preflight(p, Machine(), (100, 350)))
        (issue,) = preflight(p, Machine(), (245, 310))
        self.assertEqual((issue.opcode, issue.point), ("approach", (0, -10)))

    def test_frame_relative_to_reference(self):
        machine = Machine(edges=(-20, 0, 20, 30))
        p = program("goto 0 0\ndraw 10 10", origin="255 320")
        self.assertFalse(preflight(p, machine))
        (issue,) = preflight(with_origin(p, 256, 320), machine)
        self.assertIn("1.00 mm past right edge", issue.reason)
        self.assertEqual(machine.frame(), (225, 320, 265, 350))

    def test_page_thickness_order_and_correction(self):
        p = program("goto 20 0\ndraw 40 0\npenswap blue\ngoto 30 20\ndraw 50 20")
        plotted = reorder_color_layers(
            p, ["blue", "black"], {"black": (3, 1)}, allow_outside_page=True
        )
        issues = preflight(plotted, Machine())
        self.assertTrue(issues)
        self.assertTrue(all("1.00 mm past top edge" in i.reason for i in issues))
        self.assertEqual(plotted.instructions[issues[0].sequence].arguments, (20, -1))
        moved = fit_paper(p, "A4 portrait", {"black": (3, 1)})
        self.assertFalse(
            preflight(
                reorder_color_layers(moved, ["blue", "black"], {"black": (3, 1)}),
                Machine(),
            )
        )

    def test_sheet_fit_rotates_centres_and_round_trips(self):
        p = program("goto 3 8\ndraw 23 8\ndraw 23 18", size="40 80")
        q = fit_paper(p, "A3 portrait")
        self.assertEqual(extent(q), (43.5, 0, 253.5, 420))
        self.assertEqual((q.origin_x, q.origin_y), (96.5, 320))
        self.assertEqual(q.instructions[3].arguments, (253.5, 0))
        restored = parse_aplt(serialize_aplt(q))
        self.assertEqual(fit_paper(restored, "A3 portrait"), restored)

    def test_motor_rate_and_independent_page_and_depth_findings(self):
        fast = program("goto 0 0\ndraw 180 0", speed=200)
        self.assertTrue(
            any(
                i.kind == "Motor speed" and not i.blocking
                for i in preflight(fast, Machine())
            )
        )
        p = program("goto 0 0\ndraw 300 0", origin="400 820")
        issues = preflight(p, Machine())
        self.assertTrue(any("right edge" in i.reason for i in issues))
        self.assertTrue(any(i.kind == "Depth advisory" for i in issues))

    def test_payout_calibration_and_warning_threshold(self):
        from host.plot_layout import STEPS_PER_MM

        self.assertAlmostEqual(STEPS_PER_MM, 3200 / (math.pi * 70))
        p = program("goto 0 0\ndraw 130 0", speed=200)
        self.assertTrue(any(i.kind == "Motor speed" for i in preflight(p, Machine())))
        self.assertFalse(
            preflight(program("goto 0 0\ndraw 130 0", speed=32), Machine())
        )

    def test_valid_job_reads_pen_before_configuration_and_sends_checked_stream(self):
        p = program("goto 0 0\ndraw 130 0", speed=1200)
        self.assertTrue(any(i.kind == "Motor speed" for i in preflight(p, Machine())))

        class Device:
            def __init__(self):
                self.writes = []
                self.reply = b""

            def write(self, data):
                command = data.decode().strip()
                self.writes.append(command)
                name, *args = command.split()
                if name == "CMD":
                    answer = (
                        ("COMPLETE" if args[1] == "done" else "ACK") + " " + args[0]
                    )
                else:
                    answer = {
                        "HELLO": "READY APLT/3",
                        "POSITION": "POSITION 100 410",
                        "CONFIG": "CONFIGURED",
                        "START": "STARTED",
                    }[name]
                self.reply = (answer + "\n").encode()
                return len(data)

            def readline(self):
                answer, self.reply = self.reply, b""
                return answer

        device = Device()
        with tempfile.TemporaryDirectory() as d:
            worker = SenderWorker(
                "mock", p, queue.Queue(), queue.Queue(), Path(d) / "job.json"
            )
            with (
                patch("host.aplt_sender.serial"),
                patch(
                    "host.aplt_sender.open_serial_connection",
                    return_value=nullcontext(device),
                ),
            ):
                worker.run()
            self.assertEqual(
                [m.split()[0] for m in device.writes[:4]],
                ["HELLO", "POSITION", "CONFIG", "START"],
            )
            self.assertEqual(
                device.writes[4:],
                [f"CMD {i} {item.wire_text}" for i, item in enumerate(p.instructions)],
            )
            self.assertEqual(list(worker.events.queue)[-1], ("complete", None))

    def test_machine_profile_round_trip_and_validation(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, XDG_CONFIG_HOME=d),
        ):
            self.assertEqual(Machine.load(), Machine())
            m = Machine(edges=(-5, -5, 25, 25))
            m.save()
            self.assertEqual(Machine.load(), m)
            for edges in [(1, 0, 1, 2), (0, 2, 2, 1), (0, 0, math.inf, 1)]:
                with self.assertRaises(ValueError):
                    Machine((0, 0), edges)

    def test_worker_refuses_unsafe_initial_travel_before_start_or_checkpoint(self):
        class Connection:
            def __init__(self):
                self.messages = iter([b"READY APLT/3\n", b"POSITION 245 300\n"])
                self.writes = []

            def write(self, data):
                self.writes.append(data)
                return len(data)

            def readline(self):
                return next(self.messages)

        conn = Connection()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "job.json"
            path.write_text("original checkpoint")
            events = queue.Queue()
            worker = SenderWorker(
                "mock",
                program("goto 0 0", origin="245 320"),
                events,
                queue.Queue(),
                path,
            )
            with (
                patch("host.aplt_sender.serial", object()),
                patch(
                    "host.aplt_sender.open_serial_connection",
                    return_value=nullcontext(conn),
                ),
            ):
                worker.run()
            self.assertEqual(conn.writes, [b"HELLO\n", b"POSITION\n"])
            self.assertEqual(path.read_text(), "original checkpoint")
            self.assertEqual(events.get_nowait()[0], "status")
            self.assertEqual(events.get_nowait()[0], "preflight_failed")


class LayoutGuiTests(unittest.TestCase):
    def test_canvas_placement_and_keyboard_jogs(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        self.addCleanup(root.destroy)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, XDG_CONFIG_HOME=directory, XDG_STATE_HOME=directory),
            patch("host.aplt_sender.serial"),
            patch("host.aplt_sender.list_ports"),
        ):
            path = Path(directory) / "layout.aplt"
            path.write_text(serialize_aplt(program("goto 2 3\ndraw 42 23")))
            app = ApltSender(root)
            with patch("host.aplt_sender.choose_file", return_value=str(path)):
                app.open_file()
            app.port_var.set("fake")
            app.update_start_button()
            root.update()
            canvas = app.preview
            self.assertFalse(canvas.find_withtag("placement-box"))
            app.context_var.set(False)
            app.adjust_button.invoke()
            root.update()
            self.assertEqual(len(canvas.find_withtag("placement-handle")), 4)

            def drag(start, end, cancel=False):
                canvas.event_generate(
                    "<ButtonPress-1>", x=round(start[0]), y=round(start[1])
                )
                canvas.event_generate("<B1-Motion>", x=round(end[0]), y=round(end[1]))
                if cancel:
                    canvas.focus_force()
                    canvas.event_generate("<Escape>")
                canvas.event_generate(
                    "<ButtonRelease-1>", x=round(end[0]), y=round(end[1])
                )

            x1, y1, x2, y2 = app.placement_box
            centre = ((x1 + x2) / 2, (y1 + y2) / 2)
            original = app.placement_extent
            drag((x2, y2), centre)
            scaled = app.placement_extent
            self.assertAlmostEqual(original[0], scaled[0])
            self.assertAlmostEqual(original[1], scaled[1])
            factor = (scaled[2] - scaled[0]) / (original[2] - original[0])
            self.assertAlmostEqual(factor, 0.5, delta=0.02)
            self.assertAlmostEqual(
                (scaled[3] - scaled[1]) / (original[3] - original[1]), factor
            )
            x1, y1, x2, y2 = app.placement_box
            centre = ((x1 + x2) / 2, (y1 + y2) / 2)
            end = (centre[0] + 10, centre[1] + 8)
            drag(centre, end, cancel=True)
            self.assertEqual(app.placement_extent, scaled)
            drag(centre, end)
            placed = app.placement_extent
            self.assertGreater(placed[0], scaled[0])
            self.assertGreater(placed[1], scaled[1])
            app.adjust_button.invoke()
            self.assertFalse(canvas.find_withtag("placement-handle"))
            app.apply_thickness()
            self.assertEqual(app.placement_extent, placed)
            digest = plot_digest(app.plot_program)
            self.assertTrue(app.save())
            with patch("host.aplt_sender.choose_file", return_value=str(path)):
                app.open_file()
            self.assertEqual(plot_digest(app.plot_program), digest)
            self.assertFalse(app.dirty)
            self.assertFalse(canvas.find_withtag("placement-box"))
            app.adjust_button.invoke()
            x1, y1, x2, y2 = app.placement_box
            centre = ((x1 + x2) / 2, (y1 + y2) / 2)
            drag(centre, (centre[0] - app.canvas_scale * app.program.width, centre[1]))
            self.assertTrue(any(i.kind == "Page bounds" for i in app.issues))
            self.assertTrue(app.start_button.instate(["disabled"]))
            app.paper_var.set("A3 landscape")
            app.change_paper()
            self.assertFalse(app.program.manual_placement)
            self.assertFalse(app.start_button.instate(["disabled"]))
            app.jog_step_var.set("2.5")
            canvas.focus_force()
            root.update()
            with patch.object(app, "request_manual_action") as request:
                for key, delta in (
                    ("Up", (0, 2.5)),
                    ("Down", (0, -2.5)),
                    ("Left", (2.5, 0)),
                    ("Right", (-2.5, 0)),
                ):
                    canvas.event_generate(f"<Control-{key}>")
                    request.assert_called_with(("JOG", *delta))
                app.manual_action_pending = True
                app.update_start_button()
                canvas.event_generate("<Control-Up>")
                self.assertEqual(request.call_count, 4)

    def test_repair_save_reopen_and_recalibrate(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        self.addCleanup(root.destroy)
        root.withdraw()
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, XDG_CONFIG_HOME=d, XDG_STATE_HOME=d),
        ):
            path = Path(d) / "plot.aplt"
            path.write_text(
                serialize_aplt(program("goto -5 4\ndraw 20 4", size="30 40"))
            )
            app = ApltSender(root)
            with patch("host.aplt_sender.choose_file", return_value=str(path)):
                with patch("host.aplt_sender.list_ports") as ports:
                    from types import SimpleNamespace

                    ports.comports.return_value = [
                        SimpleNamespace(device=d)
                        for d in ("/dev/ttyUSB0", "/dev/ttyACM1", "/dev/ttyACM0")
                    ]
                    app.port_var.set("")
                    app.refresh_ports()
                    self.assertEqual(app.port_var.get(), "/dev/ttyACM0")
                    app.port_var.set("/dev/ttyUSB0")
                    app.refresh_ports()
                    self.assertEqual(app.port_var.get(), "/dev/ttyUSB0")
                app.open_file()
                app.port_var.set("test-port")
                app.update_start_button()
                self.assertFalse(app.start_button.instate(["disabled"]))
                initial = app.plot_program.instructions
                app.paper_var.set("A3 landscape")
                app.change_paper()
                self.assertEqual(extent(app.plot_program), (0, 148.5, 420, 148.5))
                self.assertEqual(
                    (app.plot_program.origin_x, app.plot_program.origin_y), (35, 320)
                )
                app.paper_var.set("A4 portrait")
                app.change_paper()
                self.assertEqual(app.plot_program.instructions, initial)
                app.apply_thickness()
                self.assertTrue(app.dirty)
                self.assertTrue(app.save())
                digest = plot_digest(app.plot_program)
                app.open_file()
                self.assertEqual(plot_digest(app.plot_program), digest)
                self.assertFalse(app.dirty)
                app.show_machine_position((235, 310))
                self.assertIn("X 10.00, Y 10.00", app.machine_position_var.get())


if __name__ == "__main__":
    unittest.main()
