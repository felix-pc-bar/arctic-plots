#!/usr/bin/env python3
"""Tkinter sender/preview for APLT files."""

import math
import hashlib
import json
import os
import queue
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

if __package__:
    from . import plot_layout as layout
    from .aplt import (
        ApltFormatError,
        MAX_THICKNESS_PASSES,
        analyze_color_layers,
        default_thickness_settings,
        estimate_instruction_durations,
        estimate_plot_duration,
        parse_aplt,
        reorder_color_layers,
        serialize_aplt,
        with_origin,
    )
else:
    import plot_layout as layout
    from aplt import (
        ApltFormatError,
        MAX_THICKNESS_PASSES,
        analyze_color_layers,
        default_thickness_settings,
        estimate_instruction_durations,
        estimate_plot_duration,
        parse_aplt,
        reorder_color_layers,
        serialize_aplt,
        with_origin,
    )


BAUD_RATE = 115200
MOTION_STALL_TIMEOUT_SECONDS = 15
MAX_MANUAL_JOG_MM = 100.0
PEN_COLORS = ("black", "red", "blue", "green", "orange", "purple", "brown")
COLORS = {
    "background": "#111827",
    "surface": "#1f2937",
    "surface_alt": "#273449",
    "foreground": "#e5e7eb",
    "muted": "#9ca3af",
    "accent": "#38bdf8",
    "selection": "#075985",
}


def choose_file(root, *, save=False, initial_path=None):
    """Prefer a sizable GTK/portal chooser; use Tk's chooser as a fallback."""
    initial_path = Path(initial_path or Path.home())
    initial_dir = initial_path if initial_path.is_dir() else initial_path.parent
    initial_name = "" if initial_path.is_dir() else initial_path.name
    zenity = shutil.which("zenity")
    if zenity:
        command = [
            zenity,
            "--file-selection",
            "--title=Save APLT file" if save else "--title=Open APLT file",
            "--width=1100",
            "--height=760",
            f"--filename={initial_dir / initial_name}",
            "--file-filter=APLT files | *.aplt",
            "--file-filter=Text files | *.txt",
        ]
        if save:
            command.extend(("--save", "--confirm-overwrite"))
        environment = os.environ.copy()
        environment["GTK_USE_PORTAL"] = "1"
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                env=environment,
                check=False,
            )
        except OSError as exc:
            messagebox.showwarning(
                "File chooser fallback",
                f"The GTK/portal file chooser could not start; using the built-in "
                f"chooser.\n\n{exc}",
                parent=root,
            )
        else:
            if result.returncode == 0:
                selected = result.stdout.strip()
                if save and Path(selected).suffix == "":
                    selected += ".aplt"
                return selected
            if result.returncode == 1 and not result.stderr.strip():
                return ""
            if result.stderr:
                messagebox.showwarning(
                    "File chooser fallback",
                    f"The GTK/portal file chooser failed; using the built-in chooser.\n\n"
                    f"{result.stderr.strip()}",
                    parent=root,
                )

    if save:
        selected = filedialog.asksaveasfilename(
            title="Save APLT file",
            defaultextension=".aplt",
            initialdir=str(initial_dir),
            initialfile=initial_name or "plot.aplt",
            filetypes=(("APLT files", "*.aplt"), ("Text files", "*.txt")),
            parent=root,
        )
        return selected
    return filedialog.askopenfilename(
        title="Open APLT file",
        initialdir=str(initial_dir),
        filetypes=(("APLT files", "*.aplt"), ("Text files", "*.txt"), ("All files", "*")),
        parent=root,
    )


def open_serial_connection(port, *, timeout, write_timeout):
    # Keep USB-serial auto-reset lines inactive so reconnecting preserves step counts.
    connection = serial.Serial(
        port=None,
        baudrate=BAUD_RATE,
        timeout=timeout,
        write_timeout=write_timeout,
    )
    connection.dtr = False
    connection.rts = False
    connection.port = port
    connection.open()
    return connection


def configure_dark_theme(root):
    root.configure(background=COLORS["background"])
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure(".", background=COLORS["background"], foreground=COLORS["foreground"])
    style.configure("TFrame", background=COLORS["background"])
    style.configure("TLabelframe", background=COLORS["background"], foreground=COLORS["foreground"])
    style.configure(
        "TLabelframe.Label",
        background=COLORS["background"],
        foreground=COLORS["accent"],
        font=("TkDefaultFont", 10, "bold"),
    )
    style.configure("TLabel", background=COLORS["background"], foreground=COLORS["foreground"])
    style.configure(
        "TButton",
        background=COLORS["surface_alt"],
        foreground=COLORS["foreground"],
        padding=(8, 5),
        width=0,
        borderwidth=0,
    )
    style.map(
        "TButton",
        background=[("active", COLORS["selection"]), ("disabled", COLORS["surface"])],
        foreground=[("disabled", COLORS["muted"])],
    )
    style.configure(
        "TEntry",
        fieldbackground=COLORS["surface"],
        foreground=COLORS["foreground"],
        insertcolor=COLORS["foreground"],
    )
    style.configure(
        "TSpinbox",
        fieldbackground=COLORS["surface"],
        foreground=COLORS["foreground"],
        arrowcolor=COLORS["foreground"],
    )
    style.configure(
        "TCombobox",
        fieldbackground=COLORS["surface"],
        foreground=COLORS["foreground"],
        background=COLORS["surface_alt"],
        arrowcolor=COLORS["foreground"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", COLORS["surface"])],
        foreground=[("readonly", COLORS["foreground"])],
        selectbackground=[("readonly", COLORS["surface"])],
        selectforeground=[("readonly", COLORS["foreground"])],
    )
    style.configure(
        "Treeview",
        background=COLORS["surface"],
        fieldbackground=COLORS["surface"],
        foreground=COLORS["foreground"],
        rowheight=36,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=COLORS["surface_alt"],
        foreground=COLORS["foreground"],
        relief="flat",
        padding=(6, 8),
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["selection"])],
        foreground=[("selected", "#ffffff")],
    )
    style.configure(
        "Horizontal.TProgressbar",
        background=COLORS["accent"],
        troughcolor=COLORS["surface"],
        borderwidth=0,
    )
    style.configure("TCheckbutton", background=COLORS["background"], foreground=COLORS["foreground"])


def preview_transform(canvas_width, canvas_height, page_width, page_height, zoom, pan_x, pan_y):
    margin = 24
    base_scale = min(
        (canvas_width - 2 * margin) / page_width,
        (canvas_height - 2 * margin) / page_height,
    )
    scale = base_scale * zoom
    left = (canvas_width - page_width * scale) / 2 + pan_x
    top = (canvas_height - page_height * scale) / 2 + pan_y
    return scale, left, top


def zoomed_preview_view(
    canvas_width,
    canvas_height,
    page_width,
    page_height,
    zoom,
    pan_x,
    pan_y,
    anchor_x,
    anchor_y,
    factor,
):
    new_zoom = min(16.0, max(0.25, zoom * factor))
    old_scale, left, top = preview_transform(
        canvas_width, canvas_height, page_width, page_height, zoom, pan_x, pan_y
    )
    unscaled_x = (anchor_x - left) / old_scale
    unscaled_y = (anchor_y - top) / old_scale
    _, centered_left, centered_top = preview_transform(
        canvas_width, canvas_height, page_width, page_height, new_zoom, 0, 0
    )
    new_scale = old_scale * new_zoom / zoom
    new_pan_x = anchor_x - centered_left - unscaled_x * new_scale
    new_pan_y = anchor_y - centered_top - unscaled_y * new_scale
    return new_zoom, new_pan_x, new_pan_y


def recovery_file_path():
    state_home = Path(
        os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    )
    return state_home / "aplt-sender" / "active-job.json"


def write_recovery_checkpoint(path, checkpoint):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=".active-job-",
        suffix=".tmp",
        delete=False,
    ) as temporary:
        json.dump(checkpoint, temporary)
        temporary.write("\n")
        temp_path = Path(temporary.name)
    os.replace(temp_path, path)


def plot_digest(program):
    payload = json.dumps(
        {
            "dimensions": [program.width, program.height],
            "origin": [program.origin_x, program.origin_y],
            "instructions": [
                instruction.wire_text for instruction in program.instructions
            ],
            "settings": [
                program.max_speed_mm_s,
                program.max_acceleration_mm_s2,
                program.max_jerk_mm_s3,
                program.pen_up_angle,
                program.pen_down_angle,
                program.pen_slew_deg_s,
                program.pen_settle_ms,
            ],
        },
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ManualControlWorker(threading.Thread):
    def __init__(self, port, events):
        super().__init__(daemon=True)
        self.port = port
        self.events = events
        self.actions = queue.Queue()
        self.stop_requested = threading.Event()
        self.connection = None

    def request(self, action):
        self.actions.put(action)

    def stop(self):
        self.stop_requested.set()

    def _send(self, line):
        payload = (line + "\n").encode("ascii")
        if self.connection.write(payload) != len(payload):
            raise RuntimeError("short write to the ESP32 serial port")

    def _read_line(self):
        raw = self.connection.readline()
        if not raw:
            return None
        try:
            return raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise RuntimeError("device sent a non-ASCII protocol response") from exc

    def _connect(self):
        deadline = time.monotonic() + 15
        next_hello = 0.0
        while time.monotonic() < deadline and not self.stop_requested.is_set():
            now = time.monotonic()
            if now >= next_hello:
                self._send("HELLO")
                next_hello = now + 0.5
            response = self._read_line()
            if response == "READY APLT/3":
                return
            if response and response.startswith("READY APLT/"):
                raise RuntimeError("Update the ESP to the APLT/3 calibration firmware.")
            if response and response.startswith("ERROR "):
                raise RuntimeError(response)
        if not self.stop_requested.is_set():
            raise TimeoutError("no APLT/3 device response; check port and firmware")

    @staticmethod
    def _parse_position(response, prefix):
        fields = response.split()
        if len(fields) != 3 or fields[0] != prefix:
            raise RuntimeError(f"malformed position response: {response}")
        try:
            x, y = float(fields[1]), float(fields[2])
        except ValueError as exc:
            raise RuntimeError(f"malformed position response: {response}") from exc
        if not math.isfinite(x) or not math.isfinite(y):
            raise RuntimeError(f"invalid position response: {response}")
        return x, y

    def _wait_for_position(self, prefix, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = self._read_line()
            if not response:
                continue
            if response.startswith("ERROR "):
                raise RuntimeError(response)
            if (
                response == "READY APLT/3"
                or response == "JOGGING"
                or response.startswith(("MOTION ", "PONG "))
            ):
                continue
            if response == "UNCALIBRATED" and prefix != "CALIBRATED":
                return None
            if response.startswith(prefix + " "):
                return self._parse_position(response, prefix)
            raise RuntimeError(f"unexpected manual-control response: {response}")
        raise TimeoutError("timed out waiting for the ESP32 position response")

    def _execute(self, action):
        if action[0] in ("POSITION", "SET_ORIGIN"):
            calibrating = action[0] == "SET_ORIGIN"
            self._send(action[0])
            position = self._wait_for_position("CALIBRATED" if calibrating else "POSITION", timeout=5)
            self.events.put(("manual_position", (self, position, "calibrated" if calibrating else "position")))
            return
        if action[0] == "JOG":
            delta_x, delta_y = action[1:]
            self._send(f"JOG {delta_x:.8g} {delta_y:.8g}")
            position = self._wait_for_position("JOGGED", timeout=60)
            self.events.put(("manual_position", (self, position, "jog")))
            return
        raise RuntimeError(f"unknown manual-control action: {action[0]}")

    def run(self):
        active_action = None
        try:
            if serial is None:
                raise RuntimeError("pyserial is missing; install host/requirements.txt")

            with open_serial_connection(
                self.port, timeout=0.05, write_timeout=1
            ) as connection:
                self.connection = connection
                self._connect()
                if self.stop_requested.is_set():
                    return
                self.events.put(("manual_connected", self))
                while not self.stop_requested.is_set():
                    try:
                        action = self.actions.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    active_action = action
                    self._execute(action)
                    active_action = None
        except Exception as exc:
            self.events.put(("manual_error", (self, str(exc), active_action)))
        finally:
            self.connection = None
            self.events.put(("manual_disconnected", self))


class SenderWorker(threading.Thread):
    def __init__(
        self,
        port,
        program,
        events,
        controls,
        checkpoint_path=None,
        checkpoint=None,
        resume=False,
        machine=None,
    ):
        super().__init__(daemon=True)
        self.port = port
        self.program = program
        self.events = events
        self.controls = controls
        self.checkpoint_path = checkpoint_path or recovery_file_path()
        self.checkpoint = dict(checkpoint or {"session_id": 1, "next_sequence": 0})
        self.machine = machine or layout.Machine()
        self.resume = resume
        self.session_id = self.checkpoint["session_id"]
        self.connection = None
        self.pause_requested = False
        self.paused = False
        self.aborting = False
        self.plot_started = False
        self.checkpoint_written = False
        self.expected_device_state = "IDLE"
        self.expected_device_sequence = 0
        self.expected_device_session = 0
        self.last_device_response = time.monotonic()
        self.last_ping_sent = self.last_device_response
        self.motion_expected = False
        self.last_motion_response = self.last_device_response

    def _send(self, line):
        payload = (line + "\n").encode("ascii")
        if self.connection.write(payload) != len(payload):
            raise RuntimeError("short write to the ESP32 serial port")

    def _process_controls(self):
        while True:
            try:
                action = self.controls.get_nowait()
            except queue.Empty:
                return

            if action == "PAUSE" and not self.pause_requested and not self.paused:
                self.pause_requested = True
                self._send("PAUSE")
                self.events.put(("status", "Pause requested; stopping at the next instruction boundary"))
            elif action == "RESUME" and self.paused:
                self.expected_device_state = "READY"
                self._send("RESUME")
            elif action == "CONTINUE":
                self._send("CONTINUE")
            elif action == "ABORT" and not self.aborting:
                self.aborting = True
                self.expected_device_state = "ABORTING"
                self.expected_device_session = 0
                self._send("ABORT")

    def _read_line(self):
        raw = self.connection.readline()
        if not raw:
            return None
        try:
            return raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise RuntimeError("device sent a non-ASCII protocol response") from exc

    def _wait_for(self, expected, timeout=30):
        deadline = time.monotonic() + timeout if timeout is not None else None
        while deadline is None or time.monotonic() < deadline:
            self._process_controls()
            response = self._read_line()
            if not response:
                now = time.monotonic()
                if (
                    self.motion_expected
                    and now - self.last_motion_response
                    >= MOTION_STALL_TIMEOUT_SECONDS
                ):
                    raise TimeoutError(
                        "The ESP32 stopped reporting motion progress; the move "
                        "may be stalled."
                    )
                if (
                    now - self.last_device_response >= 2
                    and now - self.last_ping_sent >= 2
                ):
                    self._send("PING")
                    self.last_ping_sent = now
                if now - self.last_device_response >= 8:
                    raise TimeoutError(
                        "No response from the ESP32 for 8 seconds; the USB serial "
                        "connection may be lost."
                    )
                continue
            self.last_device_response = time.monotonic()
            if response.startswith("ERROR ") or response.startswith("ABORTED"):
                raise RuntimeError(response)
            if response.startswith("PONG "):
                fields = response.split()
                try:
                    session = int(fields[3]) if len(fields) == 4 else -1
                    sequence = int(fields[2]) if len(fields) == 4 else -1
                except ValueError:
                    session = -1
                    sequence = -1
                if (
                    len(fields) != 4
                    or fields[1] != self.expected_device_state
                    or sequence != self.expected_device_sequence
                    or session != self.expected_device_session
                ):
                    raise RuntimeError(
                        "ESP32 session state changed unexpectedly "
                        f"({response}; expected PONG {self.expected_device_state} "
                        f"{self.expected_device_sequence} "
                        f"{self.expected_device_session}); the ESP32 may "
                        "have restarted or missed the current instruction."
                    )
                continue
            if response == "READY APLT/3":
                if expected == "STARTED":
                    continue
                raise RuntimeError(
                    "ESP32 restarted during the plot; its machine position may no "
                    "longer match the sender."
                )
            if response.startswith("PEN_SWAP "):
                fields = response.split(maxsplit=2)
                if len(fields) != 3:
                    raise RuntimeError(f"malformed pen-swap message: {response}")
                try:
                    sequence = int(fields[1])
                except ValueError as exc:
                    raise RuntimeError(f"malformed pen-swap message: {response}") from exc
                if sequence != self.expected_device_sequence:
                    raise RuntimeError(f"out-of-order pen-swap message: {response}")
                self.events.put(("pen_swap", fields[2]))
            elif response == "PAUSED":
                self.paused = True
                self.events.put(("paused", None))
                if expected == "PAUSED":
                    return
            elif response == "RESUMED":
                self.paused = False
                self.pause_requested = False
                self.expected_device_state = "READY"
                self.events.put(("resumed", None))
            elif response == "PAUSE_PENDING":
                self.events.put(("status", "Pause requested; finishing the current move"))
            elif response.startswith("MOTION "):
                fields = response.split()
                if len(fields) != 3:
                    raise RuntimeError(f"malformed motion progress: {response}")
                try:
                    sequence = int(fields[1])
                    percent = float(fields[2])
                except ValueError as exc:
                    raise RuntimeError(f"malformed motion progress: {response}") from exc
                if (
                    sequence != self.expected_device_sequence
                    or not math.isfinite(percent)
                    or not 0.0 <= percent <= 100.0
                ):
                    raise RuntimeError(f"invalid motion progress: {response}")
                self.last_motion_response = time.monotonic()
                self.events.put(("motion_progress", (sequence, percent)))
            elif response == expected:
                return
            elif response.startswith("ACK ") and expected.startswith("ACK "):
                if response == expected:
                    return
                raise RuntimeError(f"out-of-order acknowledgement: {response}")
            elif response.startswith("COMPLETE ") and expected.startswith("COMPLETE "):
                if response == expected:
                    return
                raise RuntimeError(f"unexpected completion response: {response}")
            elif response in ("READY APLT/3", "STARTED"):
                continue
            else:
                self.events.put(("status", response))
        raise TimeoutError(f"timed out waiting for {expected}")

    def _wait_until_resumed(self):
        while self.paused:
            self._wait_for("RESUMED", timeout=None)

    def _wait_for_paused(self):
        self.expected_device_state = "PAUSED"
        self._wait_for("PAUSED", timeout=None)

    def _write_checkpoint(self, next_sequence):
        self.checkpoint["next_sequence"] = next_sequence
        write_recovery_checkpoint(self.checkpoint_path, self.checkpoint)
        self.checkpoint_written = True

    def _attach_to_session(self):
        self._send(f"ATTACH {self.session_id}")
        deadline = time.monotonic() + 8
        response = None
        while time.monotonic() < deadline:
            response = self._read_line()
            if response == "READY APLT/3" or not response:
                continue
            if response.startswith(("PONG ", "MOTION ", "ACK ")):
                continue
            if response.startswith("PEN_SWAP "):
                fields = response.split(maxsplit=2)
                if len(fields) == 3:
                    self.events.put(("pen_swap", fields[2]))
                continue
            if response:
                break
        fields = response.split() if response else []
        if (
            len(fields) != 3
            or fields[0] != "ATTACHED"
            or fields[1] not in ("READY", "BUSY", "PAUSED")
        ):
            raise RuntimeError(
                "The ESP32 no longer has this recoverable plot session. It may "
                "have restarted; inspect and reposition the gondola manually."
            )
        try:
            device_sequence = int(fields[2])
        except ValueError as exc:
            raise RuntimeError(f"malformed attach response: {response}") from exc

        checkpoint_sequence = self.checkpoint["next_sequence"]
        if device_sequence not in (checkpoint_sequence, checkpoint_sequence + 1):
            raise RuntimeError(
                "The ESP32 sequence does not match the saved recovery point; "
                "refusing to repeat or skip an instruction."
            )
        self.expected_device_session = self.session_id

        if fields[1] == "PAUSED":
            self.expected_device_state = "PAUSED"
            self.expected_device_sequence = device_sequence
            self._send("RESUME")
            self._wait_for("RESUMED")
            fields[1] = "READY"

        if fields[1] == "BUSY":
            if device_sequence != checkpoint_sequence:
                raise RuntimeError("ESP32 reports an ambiguous in-flight sequence.")
            instruction = self.program.instructions[device_sequence]
            self.expected_device_state = "BUSY"
            self.expected_device_sequence = device_sequence
            self.motion_expected = instruction.opcode in ("goto", "draw")
            self.last_motion_response = time.monotonic()
            self.events.put(("instruction", (device_sequence, instruction)))
            expected = (
                f"COMPLETE {device_sequence}"
                if instruction.opcode == "done"
                else f"ACK {device_sequence}"
            )
            self._wait_for(
                expected,
                timeout=None if instruction.opcode == "penswap" else 3600,
            )
            self.motion_expected = False
            device_sequence += 1
            self._write_checkpoint(device_sequence)
        else:
            self._write_checkpoint(device_sequence)
        if device_sequence == len(self.program.instructions):
            return device_sequence
        if device_sequence > len(self.program.instructions):
            raise RuntimeError("Saved recovery point is beyond the program end.")
        self.expected_device_state = "READY"
        self.expected_device_sequence = device_sequence
        self.expected_device_session = self.session_id
        return device_sequence

    def _preflight_from_pen(self):
        self._send("POSITION")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = self._read_line()
            if not response or response == "READY APLT/3":
                continue
            if response.startswith("ERROR "):
                raise RuntimeError(f"Cannot check initial travel: {response}")
            if response == "UNCALIBRATED":
                self.events.put(("calibration_required", None))
                return False
            position = ManualControlWorker._parse_position(response, "POSITION")
            issues = layout.preflight(self.program, self.machine, position)
            if any(issue.blocking for issue in issues):
                self.events.put(("preflight_failed", position))
                return False
            return True
        raise TimeoutError("No ESP32 position received for the initial travel check.")

    def run(self):
        try:
            if serial is None:
                raise RuntimeError("pyserial is missing; install host/requirements.txt")

            with open_serial_connection(
                self.port, timeout=0.05, write_timeout=1
            ) as connection:
                self.connection = connection
                self.events.put(("status", f"Connecting to {self.port}"))

                ready = False
                deadline = time.monotonic() + 15
                next_hello = 0.0
                while time.monotonic() < deadline and not ready:
                    now = time.monotonic()
                    if now >= next_hello:
                        self._send("HELLO")
                        next_hello = now + 0.5
                    response = self._read_line()
                    ready = response == "READY APLT/3"
                    if response and response.startswith("READY APLT/") and not ready:
                        raise RuntimeError("Update the ESP to the APLT/3 calibration firmware.")
                if not ready:
                    raise TimeoutError("no APLT/3 device response; check port and firmware")

                self.last_device_response = time.monotonic()
                if self.resume:
                    sequence_start = self._attach_to_session()
                    self.plot_started = True
                else:
                    if not self._preflight_from_pen():
                        return
                    self.expected_device_state = "IDLE"
                    self.expected_device_sequence = 0
                    self._send(
                        "CONFIG "
                        f"{self.program.max_speed_mm_s:.17g} "
                        f"{self.program.max_acceleration_mm_s2:.17g} "
                        f"{self.program.max_jerk_mm_s3:.17g} "
                        f"{self.program.pen_up_angle} "
                        f"{self.program.pen_down_angle} "
                        f"{self.program.pen_slew_deg_s:.8g} "
                        f"{self.program.pen_settle_ms}"
                    )
                    self._wait_for("CONFIGURED")
                    self._write_checkpoint(0)
                    self.expected_device_state = "READY"
                    self.expected_device_session = self.session_id
                    self._send(
                        f"START {len(self.program.instructions)} {self.session_id}"
                    )
                    self.plot_started = True
                    self._wait_for("STARTED")
                    sequence_start = 0

                for sequence in range(
                    sequence_start, len(self.program.instructions)
                ):
                    instruction = self.program.instructions[sequence]
                    self._process_controls()
                    if self.aborting:
                        self._wait_for("ABORTED", timeout=None)
                    if self.pause_requested and not self.paused:
                        self._wait_for_paused()
                    self._wait_until_resumed()
                    self.expected_device_state = (
                        "IDLE" if instruction.opcode == "done" else "BUSY"
                    )
                    self.expected_device_sequence = (
                        sequence + 1 if instruction.opcode == "done" else sequence
                    )
                    self.motion_expected = instruction.opcode in ("goto", "draw")
                    self.last_motion_response = time.monotonic()
                    self.events.put(("instruction", (sequence, instruction)))
                    self._send(f"CMD {sequence} {instruction.wire_text}")
                    if instruction.opcode == "done":
                        expected = f"COMPLETE {sequence}"
                    else:
                        expected = f"ACK {sequence}"
                    timeout = None if instruction.opcode == "penswap" else 3600
                    self._wait_for(expected, timeout=timeout)
                    self.motion_expected = False
                    self.expected_device_sequence = sequence + 1
                    if instruction.opcode == "done":
                        self.expected_device_state = "IDLE"
                        self.expected_device_session = 0
                    else:
                        self.expected_device_state = "READY"
                    self._write_checkpoint(sequence + 1)

                    self.events.put(
                        ("progress", (sequence + 1, len(self.program.instructions)))
                    )
                    if instruction.opcode != "done":
                        self._process_controls()
                        if self.aborting:
                            self._wait_for("ABORTED", timeout=None)
                        if self.pause_requested and not self.paused:
                            self._wait_for_paused()
                        self._wait_until_resumed()

            self.events.put(("complete", None))
        except Exception as exc:
            message = str(exc)
            recovery_lost = (
                "recovery-session-mismatch" in message
                or "no longer has this recoverable plot session" in message
                or "does not match the saved recovery point" in message
                or "ambiguous in-flight sequence" in message
                or "session state changed unexpectedly" in message
                or "ESP32 restarted during the plot" in message
                or message.startswith("ERROR ")
            )
            if (self.resume or self.checkpoint_written) and (
                message.startswith("ABORTED")
                or recovery_lost
                or not self.plot_started
                and not self.resume
            ):
                self.events.put(("recovery_invalid", None))
            serial_errors = (OSError,)
            if serial is not None:
                serial_errors += (serial.SerialException,)
            if isinstance(exc, serial_errors):
                message = f"USB serial communication failed: {message}"
            if self.plot_started:
                message += (
                    "\n\nThe plot did not complete. The ESP32 may finish its current "
                    "instruction and then wait. If USB disconnected but the ESP32 "
                    "remained powered, reconnect, load the same saved APLT, and use "
                    "Resume saved plot. Resume is refused after an ESP32 reset or "
                    "sequence mismatch. Inspect the gondola and cable payout before "
                    "any manual restart."
                )
            event = "error" if self.plot_started or self.resume else "start_error"
            self.events.put((event, message))


class ApltSender:
    def __init__(self, root):
        self.root = root
        self.root.title("APLT Plotter")
        self.root.geometry("1280x820")
        self.root.minsize(1000, 680)
        configure_dark_theme(root)
        self.events = queue.Queue()
        self.controls = queue.Queue()
        self.program = None
        self.saved_program = None
        self.plot_program = None
        self.issues = []
        self.plot_extent = None
        self.machine_error = None
        try:
            self.machine = layout.Machine.load()
        except (ValueError, OSError, TypeError) as exc:
            self.machine = layout.Machine()
            self.machine_error = f"Review machine setup: {exc}"
        self.color_layers = []
        self.pen_thickness = {}
        self.pen_display_colors = {}
        self.file_path = None
        self.estimated_instruction_durations = ()
        self.checkpoint_path = recovery_file_path()
        self.recovery_error = None
        self.recovery_checkpoint = self.load_recovery_checkpoint()
        self.dirty = False
        self.worker = None
        self.manual_worker = None
        self.manual_action_pending = False
        self.manual_connected = False
        self.machine_position = None
        self.calibration_required = False
        self.machine_state_uncertain = False
        self.close_when_idle = False
        self.paused = False
        self.run_started_at = None
        self.current_instruction = None
        self.current_pen_label = None
        self.motion_percent = None
        self.dark_preview_var = tk.BooleanVar(value=True)
        self.preview_background = "#202124"
        self.preview_zoom = 1.0
        self.preview_pan_x = 0.0
        self.preview_pan_y = 0.0
        self.preview_drag_start = None
        self.adjust_var = tk.BooleanVar(value=False)
        self.placement_drag = None
        self.pending_placement = layout.Placement()

        top = ttk.Frame(root, padding=8)
        top.pack(fill=tk.X)
        self.open_button = ttk.Button(top, text="Open APLT", command=self.open_file)
        self.open_button.pack(side=tk.LEFT)
        self.save_button = ttk.Button(
            top, text="Save", command=self.save, state=tk.DISABLED
        )
        self.save_button.pack(side=tk.LEFT, padx=(4, 0))
        self.save_as_button = ttk.Button(
            top, text="Save As", command=self.save_as, state=tk.DISABLED
        )
        self.save_as_button.pack(side=tk.LEFT, padx=4)
        self.settings_button = ttk.Button(
            top, text="Plot settings", command=self.open_plot_settings
        )
        self.settings_button.pack(side=tk.LEFT, padx=(4, 10))
        self.file_label = ttk.Label(top, text="No file loaded", width=24)
        self.file_label.pack(side=tk.LEFT, padx=8)

        connection_bar = ttk.Frame(root, padding=(8, 0, 8, 4))
        connection_bar.pack(fill=tk.X)
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(
            connection_bar, textvariable=self.port_var, width=20, state="readonly"
        )
        self.port_box.pack(side=tk.LEFT, padx=8)
        self.port_box.bind("<<ComboboxSelected>>", self.on_port_selected)
        self.refresh_button = ttk.Button(
            connection_bar, text="Refresh ports", command=self.refresh_ports
        )
        self.refresh_button.pack(side=tk.LEFT)
        self.start_button = ttk.Button(
            connection_bar, text="Start", command=self.start, state=tk.DISABLED
        )
        self.start_button.pack(side=tk.LEFT, padx=(8, 2))
        self.resume_button = ttk.Button(
            connection_bar,
            text="Resume saved plot",
            command=lambda: self.start(resume=True),
            state=tk.DISABLED,
        )
        self.resume_button.pack(side=tk.LEFT, padx=2)
        self.pause_button = ttk.Button(
            connection_bar,
            text="Pause (Space)",
            command=self.toggle_pause,
            state=tk.DISABLED,
        )
        self.pause_button.pack(side=tk.LEFT, padx=2)
        self.abort_button = ttk.Button(
            connection_bar, text="Abort", command=self.abort, state=tk.DISABLED
        )
        self.abort_button.pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(
            top,
            text="Dark preview",
            variable=self.dark_preview_var,
            command=self.set_preview_theme,
        ).pack(side=tk.RIGHT, padx=8)

        preview_toolbar = ttk.Frame(root, padding=(8, 0, 8, 2))
        preview_toolbar.pack(fill=tk.X)
        ttk.Button(
            preview_toolbar, text="Reset view", command=self.reset_preview_view
        ).pack(side=tk.RIGHT)
        self.context_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            preview_toolbar,
            text="Machine and page",
            variable=self.context_var,
            command=self.reset_preview_view,
        ).pack(side=tk.LEFT)
        self.paper_var = tk.StringVar(value="A4 portrait")
        self.paper_box = ttk.Combobox(preview_toolbar, textvariable=self.paper_var,
                                     values=tuple(layout.PAPERS), width=14, state="disabled")
        self.paper_box.pack(side=tk.LEFT, padx=4)
        self.paper_box.bind("<<ComboboxSelected>>", self.change_paper)
        self.adjust_button = ttk.Checkbutton(
            preview_toolbar, text="Adjust position & scale", variable=self.adjust_var,
            command=self.reset_preview_view,
        )
        self.adjust_button.pack(side=tk.LEFT, padx=4)
        self.machine_button = ttk.Button(
            preview_toolbar, text="Machine setup…", command=self.open_machine_setup
        )
        self.machine_button.pack(side=tk.LEFT)
        self.details_button = ttk.Button(
            preview_toolbar,
            text="Bounds details",
            command=self.show_issues,
            state=tk.DISABLED,
        )
        self.details_button.pack(side=tk.LEFT, padx=4)
        content = ttk.Panedwindow(root, orient=tk.HORIZONTAL)
        content.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        preview_frame = ttk.Frame(content)
        self.layout_var = tk.StringVar()
        layout_label = ttk.Label(preview_frame, textvariable=self.layout_var)
        layout_label.pack(anchor=tk.W)
        self.bounds_var = tk.StringVar(value=self.machine_error or "")
        self.bounds_label = ttk.Label(
            preview_frame, textvariable=self.bounds_var, wraplength=620, justify=tk.LEFT
        )
        self.bounds_label.pack(anchor=tk.W)

        def wrap_summary(event):
            width = max(100, event.width - 8)
            layout_label.configure(wraplength=width)
            self.bounds_label.configure(wraplength=width)

        preview_frame.bind("<Configure>", wrap_summary)
        self.preview = tk.Canvas(
            preview_frame,
            background=self.preview_background,
            highlightthickness=1,
        )
        self.preview.pack(fill=tk.BOTH, expand=True)
        self.preview.bind("<Configure>", lambda _event: self.draw_preview())
        self.preview.bind("<ButtonPress-1>", self.begin_preview_pan)
        self.preview.bind("<B1-Motion>", self.update_preview_pan)
        self.preview.bind("<ButtonRelease-1>", self.finish_preview_drag)
        self.preview.bind("<Escape>", self.cancel_preview_drag)
        self.preview.bind("<MouseWheel>", self.on_preview_wheel)
        self.preview.bind("<Button-4>", lambda event: self.zoom_preview(event, 1.15))
        self.preview.bind("<Button-5>", lambda event: self.zoom_preview(event, 1 / 1.15))

        machine_frame = ttk.LabelFrame(
            preview_frame, text="Manual machine positioning", padding=6
        )
        machine_frame.pack(fill=tk.X, pady=(6, 0))
        machine_status = ttk.Frame(machine_frame)
        machine_status.pack(fill=tk.X)
        self.machine_position_var = tk.StringVar(value="ESP position: unknown")
        self.origin_var = tk.StringVar(value="APLT origin: not set")
        ttk.Label(machine_status, textvariable=self.machine_position_var).pack(
            anchor=tk.W
        )
        ttk.Label(
            machine_status,
            textvariable=self.origin_var,
            foreground=COLORS["muted"],
        ).pack(anchor=tk.W)

        jog_controls = ttk.Frame(machine_frame)
        jog_controls.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(jog_controls, text="Ctrl+arrows · jog step (mm)").pack(side=tk.LEFT)
        self.jog_step_var = tk.StringVar(value="10.0")
        self.jog_step_entry = ttk.Entry(
            jog_controls, width=6, textvariable=self.jog_step_var
        )
        self.jog_step_entry.pack(side=tk.LEFT, padx=(4, 8))
        self.jog_buttons = []
        for key, label, delta_x, delta_y in (
            ("Right", "X− right", -1.0, 0.0),
            ("Left", "X+ left", 1.0, 0.0),
            ("Down", "Y− down", 0.0, -1.0),
            ("Up", "Y+ up", 0.0, 1.0),
        ):
            button = ttk.Button(
                jog_controls,
                text=label,
                command=lambda x=delta_x, y=delta_y: self.jog(x, y),
            )
            button.pack(side=tk.LEFT, padx=2)
            self.jog_buttons.append(button)
            root.bind(f"<Control-{key}>", lambda event, b=button: self.keyboard_jog(event, b))
        origin_controls = ttk.Frame(machine_frame)
        origin_controls.pack(fill=tk.X, pady=4)
        self.position_button = ttk.Button(
            origin_controls,
            text="Read position",
            command=self.refresh_machine_position,
        )
        self.position_button.pack(side=tk.LEFT, padx=(8, 2))
        self.set_origin_button = ttk.Button(
            origin_controls,
            text="Set machine origin",
            command=lambda: self.request_manual_action(("SET_ORIGIN",)),
            state=tk.DISABLED,
        )
        self.set_origin_button.pack(side=tk.LEFT, padx=2)
        ttk.Label(
            machine_frame,
            text=f"After a reset, jog to the centreline {layout.ORIGIN[1]:g} mm below the spool exits, then set machine origin.",
            wraplength=580,
            foreground=COLORS["muted"],
        ).pack(anchor=tk.W)

        color_frame = ttk.LabelFrame(
            content, text="Pen order (top plots first)", padding=6
        )
        ttk.Style(root).configure("ColorTable.Treeview", rowheight=36)
        table = ttk.Frame(color_frame)
        table.pack(fill=tk.BOTH, expand=True)
        self.color_tree = ttk.Treeview(
            table,
            columns=("pen", "segments", "strokes", "distance", "passes"),
            show="headings",
            height=8,
            selectmode="browse",
            style="ColorTable.Treeview",
        )
        self.color_tree.heading("pen", text="Pen / colour")
        self.color_tree.heading("segments", text="Segments")
        self.color_tree.heading("strokes", text="Strokes")
        self.color_tree.heading("distance", text="Draw distance")
        self.color_tree.heading("passes", text="Passes")
        self.color_tree.column("pen", width=130, anchor=tk.W)
        self.color_tree.column("segments", width=65, anchor=tk.E)
        self.color_tree.column("strokes", width=55, anchor=tk.E)
        self.color_tree.column("distance", width=95, anchor=tk.E)
        self.color_tree.column("passes", width=55, anchor=tk.E)
        color_scrollbar = ttk.Scrollbar(
            table, orient=tk.VERTICAL, command=self.color_tree.yview
        )
        self.color_tree.configure(yscrollcommand=color_scrollbar.set)
        self.color_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        color_scrollbar.pack(side=tk.LEFT, fill=tk.Y)
        self.color_tree.bind("<<TreeviewSelect>>", lambda _event: self.on_color_select())

        order_buttons = ttk.Frame(color_frame)
        order_buttons.pack(fill=tk.X, pady=4)
        self.move_up_button = ttk.Button(
            order_buttons, text="Move up", command=lambda: self.move_color(-1)
        )
        self.move_up_button.pack(side=tk.LEFT)
        self.move_down_button = ttk.Button(
            order_buttons, text="Move down", command=lambda: self.move_color(1)
        )
        self.move_down_button.pack(side=tk.LEFT, padx=4)

        thickness_frame = ttk.LabelFrame(
            color_frame, text="Selected pen thickness", padding=6
        )
        thickness_frame.pack(fill=tk.X, pady=(8, 0))
        self.selected_pen_var = tk.StringVar(value="Select a pen")
        ttk.Label(thickness_frame, textvariable=self.selected_pen_var).pack(
            anchor=tk.W, pady=(0, 4)
        )
        ttk.Label(
            thickness_frame,
            text="Extra spread is about (passes - 1) x offset, plus the pen mark.",
            wraplength=360,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 4))
        thickness_controls = ttk.Frame(thickness_frame)
        thickness_controls.pack(fill=tk.X)
        ttk.Label(thickness_controls, text="Passes").pack(side=tk.LEFT)
        self.passes_var = tk.StringVar(value="1")
        self.passes_spinbox = ttk.Spinbox(
            thickness_controls,
            from_=1,
            to=MAX_THICKNESS_PASSES,
            width=4,
            textvariable=self.passes_var,
            state="readonly",
        )
        self.passes_spinbox.pack(side=tk.LEFT, padx=(4, 10))
        ttk.Label(thickness_controls, text="Offset (mm)").pack(side=tk.LEFT)
        self.offset_var = tk.StringVar(value="0.2")
        self.offset_entry = ttk.Entry(
            thickness_controls, width=7, textvariable=self.offset_var
        )
        self.offset_entry.pack(side=tk.LEFT, padx=4)
        self.apply_thickness_button = ttk.Button(
            thickness_controls, text="Apply", command=self.apply_thickness
        )
        self.apply_thickness_button.pack(side=tk.RIGHT)
        content.add(preview_frame, weight=4)
        content.add(color_frame, weight=2)

        bottom = ttk.Frame(root, padding=8)
        bottom.pack(fill=tk.X)
        self.progress = ttk.Progressbar(bottom, mode="determinate", maximum=1)
        self.progress.pack(fill=tk.X)
        self.run_detail_var = tk.StringVar(value="Load a file to see pen details.")
        ttk.Label(
            bottom,
            textvariable=self.run_detail_var,
            wraplength=900,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(4, 0))
        self.status_var = tk.StringVar(value="Load a file to preview it.")
        ttk.Label(
            bottom,
            textvariable=self.status_var,
            wraplength=900,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(4, 0))

        root.bind_all("<space>", self.on_space)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_ports()
        if self.recovery_error:
            self.status_var.set(
                f"Recovery checkpoint ignored: {self.recovery_error}"
            )
        self.update_manual_controls()
        self.root.after(50, self.poll_events)

    def load_recovery_checkpoint(self):
        try:
            with self.checkpoint_path.open("r", encoding="utf-8") as file:
                checkpoint = json.load(file)
            required = {
                "source_path",
                "stream_digest",
                "session_id",
                "next_sequence",
                "instruction_count",
            }
            if (
                not isinstance(checkpoint, dict)
                or not required.issubset(checkpoint)
                or not isinstance(checkpoint["session_id"], int)
                or not 1 <= checkpoint["session_id"] <= 0xFFFFFFFF
                or not isinstance(checkpoint["source_path"], str)
                or not isinstance(checkpoint["stream_digest"], str)
                or not isinstance(checkpoint["next_sequence"], int)
                or not isinstance(checkpoint["instruction_count"], int)
                or checkpoint["instruction_count"] < 5
                or not 0 <= checkpoint["next_sequence"] <= checkpoint["instruction_count"]
            ):
                raise ValueError("invalid recovery checkpoint fields")
            return checkpoint
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            self.recovery_error = str(exc)
            return None

    def update_order_buttons(self):
        selection = self.color_tree.selection()
        if not selection:
            self.move_up_button.configure(state=tk.DISABLED)
            self.move_down_button.configure(state=tk.DISABLED)
            self.apply_thickness_button.configure(state=tk.DISABLED)
            return
        index = self.color_tree.index(selection[0])
        self.move_up_button.configure(
            state=tk.NORMAL if index > 0 and self.worker is None else tk.DISABLED
        )
        self.move_down_button.configure(
            state=(
                tk.NORMAL
                if index < len(self.color_layers) - 1 and self.worker is None
                else tk.DISABLED
            )
        )
        self.apply_thickness_button.configure(
            state=tk.NORMAL if self.worker is None else tk.DISABLED
        )

    def on_color_select(self):
        self.update_order_buttons()
        selection = self.color_tree.selection()
        if not selection:
            self.selected_pen_var.set("Select a pen")
            return
        index = self.color_tree.index(selection[0])
        label = self.color_layers[index].label
        passes, spacing = self.pen_thickness[label]
        self.selected_pen_var.set(f"Pen: {label}")
        self.passes_var.set(str(passes))
        self.offset_var.set(f"{spacing:g}")

    def refresh_color_table(self, selected_label=None):
        self.color_tree.delete(*self.color_tree.get_children())
        previous_colors = self.pen_display_colors
        self.pen_display_colors = {}
        plotted_layers = {
            layer.label: layer for layer in analyze_color_layers(self.plot_program)
        }
        fallback_index = 0
        for index, layer in enumerate(self.color_layers):
            if self.dark_preview_var.get() and layer.label.lower() == "black":
                display_color = "#e5e7eb"
            else:
                try:
                    self.preview.winfo_rgb(layer.label)
                    display_color = layer.label
                except tk.TclError:
                    display_color = previous_colors.get(layer.label)
                    if display_color is None:
                        display_color = PEN_COLORS[fallback_index % len(PEN_COLORS)]
                        fallback_index += 1
            self.pen_display_colors[layer.label] = display_color
            tag = f"pen_{index}"
            self.color_tree.tag_configure(tag, foreground=display_color)
            self.color_tree.insert(
                "",
                tk.END,
                iid=tag,
                values=(
                    layer.label,
                    plotted_layers.get(layer.label, layer).segment_count,
                    len(plotted_layers.get(layer.label, layer).strokes),
                    f"{plotted_layers.get(layer.label, layer).distance_mm:.1f} mm",
                    self.pen_thickness[layer.label][0],
                ),
                tags=(tag,),
            )
        selected_index = next(
            (
                index
                for index, layer in enumerate(self.color_layers)
                if layer.label == selected_label
            ),
            None,
        )
        if selected_index is not None:
            item = f"pen_{selected_index}"
            self.color_tree.selection_set(item)
        elif self.color_tree.get_children():
            self.color_tree.selection_set(self.color_tree.get_children()[0])
        self.on_color_select()

    def move_color(self, offset):
        selection = self.color_tree.selection()
        if not selection or self.worker is not None:
            return
        index = self.color_tree.index(selection[0])
        target = index + offset
        if not 0 <= target < len(self.color_layers):
            return
        reordered_layers = list(self.color_layers)
        reordered_layers[index], reordered_layers[target] = (
            reordered_layers[target],
            reordered_layers[index],
        )
        selected_label = reordered_layers[target].label
        self.color_layers = reordered_layers
        self.rebuild_plot()
        self.mark_dirty()
        self.refresh_color_table(selected_label)
        self.progress.configure(maximum=len(self.plot_program.instructions), value=0)
        self.draw_preview()
        self.update_run_details()

    def apply_thickness(self):
        selection = self.color_tree.selection()
        if not selection or self.worker is not None:
            return
        label = self.color_layers[self.color_tree.index(selection[0])].label
        try:
            passes = int(self.passes_var.get())
            spacing = float(self.offset_var.get())
            if (
                not 1 <= passes <= MAX_THICKNESS_PASSES
                or not math.isfinite(spacing)
                or spacing <= 0.0
            ):
                raise ValueError(
                    f"passes must be 1-{MAX_THICKNESS_PASSES} and offset must be positive"
                )
        except ValueError as exc:
            messagebox.showerror("Invalid thickness", str(exc), parent=self.root)
            return

        updated_settings = dict(self.pen_thickness)
        updated_settings[label] = (passes, spacing)
        try:
            source = self.program if self.program.manual_placement else self.fitted_program(updated_settings)
            self.rebuild_plot(source,
                              thickness=updated_settings)
        except ValueError as exc:
            messagebox.showerror("Invalid thickness", str(exc), parent=self.root)
            return
        self.pen_thickness = updated_settings
        self.mark_dirty()
        self.refresh_color_table(label)
        self.progress.configure(maximum=len(self.plot_program.instructions), value=0)
        self.draw_preview()
        self.update_run_details()
        self.status_var.set(f"{label}: {passes} pass(es), {spacing:g} mm pass offset")

    def set_preview_theme(self):
        self.preview_background = (
            "#202124" if self.dark_preview_var.get() else "white"
        )
        self.preview.configure(background=self.preview_background)
        if self.plot_program is not None:
            self.refresh_color_table()
        self.draw_preview()
        if self.program is not None:
            self.mark_dirty()

    def open_plot_settings(self):
        if self.program is None or self.worker is not None:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Plot and pen settings")
        dialog.configure(background=COLORS["background"])
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=18)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            body,
            text="Motion limits",
            font=("TkDefaultFont", 12, "bold"),
            foreground=COLORS["accent"],
        ).grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 8))
        ttk.Label(
            body,
            text=(
                "Speed has no configured ceiling. Motor rates above 800 steps/s are advisory. "
                "Acceleration and jerk limits are 500 mm/s² and 2000 mm/s³."
            ),
            wraplength=440,
        ).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(0, 12))

        values = self.settings_for(self.program)
        fields = (
            ("Max speed (mm/s)", str(values[0])),
            ("Acceleration (mm/s²)", str(values[1])),
            ("Jerk (mm/s³)", str(values[2])),
            ("Pen up angle (°)", str(values[3])),
            ("Pen down angle (°)", str(values[4])),
            ("Servo slew (°/s)", str(values[5])),
            ("Servo settle (ms)", str(values[6])),
        )
        entries = []
        for row, (label, value) in enumerate(fields, start=2):
            ttk.Label(body, text=label).grid(
                row=row, column=0, sticky=tk.W, padx=(0, 24), pady=4
            )
            entry = ttk.Entry(body, width=18)
            entry.insert(0, value)
            entry.grid(row=row, column=1, sticky=tk.EW, pady=4)
            entries.append(entry)

        ttk.Label(
            body,
            text="Servo moves one degree at a time; it stays stationary during "
            "each pen transition. Lower speed/acceleration/jerk for early tests.",
            wraplength=420,
            justify=tk.LEFT,
        ).grid(row=9, column=0, columnspan=2, sticky=tk.W, pady=(12, 14))

        def apply_settings():
            try:
                speed, acceleration, jerk = (
                    float(entries[index].get()) for index in range(3)
                )
                up_angle, down_angle = (
                    int(entries[index].get()) for index in range(3, 5)
                )
                servo_slew = float(entries[5].get())
                settle_ms = int(entries[6].get())
                candidate = replace(
                    self.program,
                    max_speed_mm_s=speed,
                    max_acceleration_mm_s2=acceleration,
                    max_jerk_mm_s3=jerk,
                    pen_up_angle=up_angle,
                    pen_down_angle=down_angle,
                    pen_slew_deg_s=servo_slew,
                    pen_settle_ms=settle_ms,
                )
                serialize_aplt(candidate)
                self.rebuild_plot(candidate)
            except (ValueError, ApltFormatError) as exc:
                messagebox.showerror(
                    "Invalid plot settings", str(exc), parent=dialog
                )
                return

            self.mark_dirty()
            self.progress.configure(
                maximum=len(self.plot_program.instructions), value=0
            )
            self.draw_preview()
            self.update_run_details()
            self.status_var.set("Plot settings updated; save to keep them in the APLT.")
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=10, column=0, columnspan=2, sticky=tk.E)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=(8, 0)
        )
        ttk.Button(buttons, text="Apply", command=apply_settings).pack(side=tk.RIGHT)
        dialog.bind("<Return>", lambda _event: apply_settings())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def mark_dirty(self):
        if self.program is None:
            return
        current_order = tuple(layer.label for layer in self.color_layers)
        current_theme = "dark" if self.dark_preview_var.get() else "light"
        saved_settings = default_thickness_settings(self.program)
        self.dirty = (
            self.program != self.saved_program
            or current_order != self.program.pen_order
            or current_theme != self.program.preview_theme
            or self.pen_thickness != saved_settings
        )
        self.update_file_label()
        self.update_resume_button()

    def update_resume_button(self):
        if (
            self.worker is not None
            or self.manual_action_pending
            or self.machine_state_uncertain
            or self.machine_error
            or self.recovery_checkpoint is None
            or any(issue.blocking and issue.opcode != "approach" for issue in self.issues)
            or self.program is None
            or self.plot_program is None
            or self.dirty
            or self.file_path is None
            or self.recovery_checkpoint["next_sequence"]
            >= self.recovery_checkpoint["instruction_count"]
        ):
            self.resume_button.configure(state=tk.DISABLED)
            return
        matches = (
            os.path.abspath(self.file_path)
            == os.path.abspath(self.recovery_checkpoint["source_path"])
            and len(self.plot_program.instructions)
            == self.recovery_checkpoint["instruction_count"]
            and plot_digest(self.plot_program)
            == self.recovery_checkpoint["stream_digest"]
        )
        self.resume_button.configure(
            state=tk.NORMAL if matches and self.port_var.get() else tk.DISABLED
        )

    @staticmethod
    def settings_for(program):
        return (
            program.max_speed_mm_s,
            program.max_acceleration_mm_s2,
            program.max_jerk_mm_s3,
            program.pen_up_angle,
            program.pen_down_angle,
            program.pen_slew_deg_s,
            program.pen_settle_ms,
        )

    def update_file_label(self):
        if self.file_path is None:
            self.file_label.configure(text="No file loaded")
            return
        name = self.file_path.rsplit("/", 1)[-1]
        self.file_label.configure(text=f"{name}{'*' if self.dirty else ''}")

    def write_program(self, path):
        try:
            text = serialize_aplt(
                self.program,
                pen_order=tuple(layer.label for layer in self.color_layers),
                preview_theme="dark" if self.dark_preview_var.get() else "light",
                thickness_by_pen=self.pen_thickness,
            )
            saved_program = parse_aplt(text)
            with open(path, "w", encoding="utf-8", newline="\n") as file:
                file.write(text)
        except (OSError, ApltFormatError) as exc:
            messagebox.showerror("Could not save APLT", str(exc), parent=self.root)
            return False

        self.program = self.saved_program = saved_program
        self.rebuild_plot()
        self.file_path = path
        self.dirty = False
        self.update_file_label()
        self.update_start_button()
        self.status_var.set(f"Saved {path}")
        return True

    def save(self):
        if self.program is None:
            return False
        if self.file_path is None:
            return self.save_as()
        return self.write_program(self.file_path)

    def save_as(self):
        if self.program is None:
            return False
        path = choose_file(self.root, save=True, initial_path=self.file_path)
        if not path:
            return False
        return self.write_program(path)

    def confirm_discard_changes(self):
        if not self.dirty:
            return True
        choice = messagebox.askyesnocancel(
            "Unsaved APLT changes",
            "Save changes to the plot placement, page origin, and settings?",
            parent=self.root,
        )
        if choice is None:
            return False
        if choice:
            return self.save()
        return True

    def refresh_ports(self):
        if self.manual_worker is not None and not self.manual_action_pending:
            self.stop_manual_worker()
        if list_ports is None:
            ports = []
        else:
            ports = sorted((p.device for p in list_ports.comports()),
                           key=lambda port: (not Path(port).name.startswith("ttyACM"), port))
        self.port_box["values"] = ports
        if ports and self.port_var.get() not in ports:
            self.port_var.set(ports[0])
            self.forget_position()
        elif not ports:
            self.port_var.set("")
            self.forget_position()
        self.update_start_button()

    def on_port_selected(self, _event):
        self.forget_position()
        if self.manual_worker is not None and not self.manual_action_pending:
            self.stop_manual_worker()
        self.update_start_button()

    def update_start_button(self):
        if (
            self.worker is None
            and not self.manual_action_pending
            and not self.machine_state_uncertain
            and self.plot_program is not None
            and not self.calibration_required
            and not any(issue.blocking for issue in self.issues) and not self.machine_error
            and self.port_var.get()
        ):
            self.start_button.configure(state=tk.NORMAL)
        else:
            self.start_button.configure(state=tk.DISABLED)
        self.update_resume_button()
        self.update_manual_controls()

    def update_manual_controls(self):
        editable = self.worker is None and not self.manual_action_pending
        self.paper_box.configure(
            state="readonly" if editable and self.program else tk.DISABLED
        )
        can_adjust = editable and self.program is not None
        self.adjust_button.configure(state=tk.NORMAL if can_adjust else tk.DISABLED)
        if not can_adjust and self.adjust_var.get():
            self.adjust_var.set(False)
            self.cancel_preview_drag()
        self.machine_button.configure(state=tk.NORMAL if editable else tk.DISABLED)
        enabled = (
            self.worker is None
            and not self.manual_action_pending
            and self.port_var.get()
            and serial is not None
        )
        jog_state = (
            tk.NORMAL
            if enabled and not self.machine_state_uncertain
            else tk.DISABLED
        )
        for button in self.jog_buttons:
            button.configure(state=jog_state)
        self.jog_step_entry.configure(state=jog_state)
        self.position_button.configure(
            state=tk.NORMAL if enabled else tk.DISABLED
        )
        self.set_origin_button.configure(
            state=(
                tk.NORMAL
                if enabled
                else tk.DISABLED
            )
        )
        self.port_box.configure(
            state="disabled" if self.worker is not None or self.manual_action_pending else "readonly"
        )
        self.refresh_button.configure(
            state=tk.DISABLED if self.worker is not None or self.manual_action_pending else tk.NORMAL
        )

    def request_manual_action(self, action):
        if self.worker is not None or self.manual_action_pending:
            return
        if serial is None:
            messagebox.showerror(
                "Missing dependency",
                "pyserial is missing; install host/requirements.txt",
                parent=self.root,
            )
            return
        port = self.port_var.get()
        if not port:
            messagebox.showerror(
                "No serial port", "Select the ESP32 serial port.", parent=self.root
            )
            return
        if self.manual_worker is None or not self.manual_worker.is_alive():
            self.manual_worker = ManualControlWorker(port, self.events)
            self.manual_worker.start()
        self.manual_action_pending = True
        self.update_start_button()
        self.status_var.set("Connecting to the ESP32 for manual control…")
        self.manual_worker.request(action)

    def refresh_machine_position(self):
        self.request_manual_action(("POSITION",))

    def keyboard_jog(self, event, button):
        if (event.widget.winfo_toplevel() == self.root and self.root.grab_current() is None
                and self.placement_drag is None and not button.instate(["disabled"])):
            button.invoke()
        return "break"

    def jog(self, direction_x, direction_y):
        try:
            step = float(self.jog_step_var.get())
            if (
                not math.isfinite(step)
                or step <= 0.0
                or step > MAX_MANUAL_JOG_MM
            ):
                raise ValueError(
                    f"jog step must be greater than 0 and at most "
                    f"{MAX_MANUAL_JOG_MM:g} mm"
                )
        except ValueError as exc:
            messagebox.showerror("Invalid jog step", str(exc), parent=self.root)
            return
        self.request_manual_action(
            ("JOG", direction_x * step, direction_y * step)
        )

    def stop_manual_worker(self):
        worker = self.manual_worker
        if worker is None:
            return True
        if self.manual_action_pending:
            return False
        worker.stop()
        worker.join(timeout=1)
        if worker.is_alive():
            return False
        if self.manual_worker is worker:
            self.manual_worker = None
        self.manual_connected = False
        return True

    def open_file(self):
        path = choose_file(self.root, initial_path=self.file_path)
        if not path:
            return
        if not self.confirm_discard_changes():
            return
        try:
            with open(path, "r", encoding="utf-8") as file:
                program = parse_aplt(file.read(), allow_outside_page=True)
        except (OSError, UnicodeError, ApltFormatError) as exc:
            messagebox.showerror("Could not load APLT", str(exc), parent=self.root)
            return

        loaded = program
        paper = layout.default_paper(program)
        try:
            if program.manual_placement and (program.width, program.height) == layout.PAPERS[paper]:
                # The saved coordinates already contain the manual transform.
                program = with_origin(program, layout.ORIGIN[0] - program.width/2, layout.ORIGIN[1])
            else:
                program = layout.fit_paper(program, paper)
        except ValueError as exc:
            messagebox.showerror("Could not fit plot", str(exc), parent=self.root)
            return
        source_layers = analyze_color_layers(program)
        layers_by_label = {layer.label: layer for layer in source_layers}
        color_layers = [layers_by_label[label] for label in program.pen_order]
        pen_thickness = default_thickness_settings(program)
        try:
            plot_program = reorder_color_layers(
                program,
                [layer.label for layer in color_layers],
                pen_thickness, allow_outside_page=True,
            )
        except ApltFormatError as exc:
            messagebox.showerror("Could not prepare plot", str(exc), parent=self.root)
            return

        self.program, self.saved_program = program, loaded
        self.adjust_var.set(False)
        self.paper_source = loaded
        self.paper_var.set(paper)
        self.placement_extent = layout.artwork_extent(program)
        self.plot_extent = layout.extent(plot_program)
        self.color_layers = color_layers
        self.pen_thickness = pen_thickness
        self.plot_program = plot_program
        self.estimated_instruction_durations = estimate_instruction_durations(
            self.plot_program
        )
        self.pen_display_colors = {}
        self.dirty = program != loaded
        self.run_started_at = None
        self.current_instruction = None
        self.current_pen_label = None
        self.motion_percent = None
        self.paused = False
        self.file_path = path
        self.refresh_layout()
        self.reset_preview_view()
        self.dark_preview_var.set(program.preview_theme == "dark")
        self.preview_background = (
            "#202124" if self.dark_preview_var.get() else "white"
        )
        self.preview.configure(background=self.preview_background)
        self.update_file_label()
        self.save_button.configure(state=tk.NORMAL)
        self.save_as_button.configure(state=tk.NORMAL)
        self.refresh_color_table()
        self.progress.configure(maximum=len(self.plot_program.instructions), value=0)
        plotted_layers = analyze_color_layers(self.plot_program)
        self.status_var.set(
            f"{program.width:g} × {program.height:g} mm; "
            f"{len(self.color_layers)} pens; "
            f"{sum(layer.distance_mm for layer in plotted_layers):.1f} mm of drawing"
        )
        self.update_run_details()
        self.update_start_button()
        self.draw_preview()

    def rebuild_plot(self, program=None, thickness=None):
        source = program or self.program
        self.plot_program = reorder_color_layers(
            source,
            [layer.label for layer in self.color_layers],
            self.pen_thickness if thickness is None else thickness,
            allow_outside_page=True,
        )
        self.program = source
        self.placement_extent = layout.artwork_extent(source)
        self.plot_extent = layout.extent(self.plot_program)
        self.estimated_instruction_durations = estimate_instruction_durations(
            self.plot_program
        )
        self.refresh_layout()

    def show_machine_position(self, position):
        x, y = layout.ORIGIN[0]-position[0], layout.ORIGIN[1]-position[1]
        self.machine_position_var.set(f"Pen from machine zero · X {x:.2f}, Y {y:.2f} mm (+left, +up)")

    def forget_position(self):
        self.machine_position = None
        self.calibration_required = False
        self.machine_position_var.set("ESP position: unknown")
        self.refresh_layout()
        self.draw_preview()

    def refresh_layout(self):
        if self.plot_program is None:
            self.bounds_var.set(self.machine_error or "")
            self.update_start_button()
            return
        p = self.plot_program
        self.issues = layout.preflight(p, self.machine, self.machine_position)
        # Grouping pens may discard redundant pen-up waypoints. A saved APLT
        # must still have valid source coordinates for other v1 readers.
        reported = {i.point for i in self.issues if i.kind == "Page bounds"}
        for item in self.program.instructions:
            if item.opcode in ("goto", "draw") and item.arguments not in reported:
                outside = layout.edge_violation(
                    item.arguments, (0, 0, p.width, p.height)
                )
                if outside:
                    self.issues.append(
                        layout.Issue(
                            item.source_line,
                            "source line",
                            item.arguments,
                            "Page bounds",
                            f"{outside}. Reposition the source plot.",
                        )
                    )
                    reported.add(item.arguments)
        l, t, r, b = self.plot_extent
        orientation = (
            "square"
            if p.width == p.height
            else ("portrait" if p.height > p.width else "landscape")
        )
        self.layout_var.set(
            f"Page {p.width:g} × {p.height:g} mm ({orientation})    "
            f"Plot {r - l:.2f} × {b - t:.2f} mm at ({l:.2f}, {t:.2f})"
        )
        rx, ry = self.machine.reference
        self.origin_var.set(
            f"Sheet centred · top edge at machine zero ({rx:g}, {ry:g} mm from left exit)"
        )
        if self.machine_error:
            message = self.machine_error
        elif self.issues:
            self.issues.sort(key=lambda issue: not issue.blocking)
            first = self.issues[0]
            status = "Plot blocked" if first.blocking else "Advisory"
            message = f"{status} · {first.description()}"
            other_kinds = sorted({issue.kind.lower() for issue in self.issues if issue.kind != first.kind})
            if other_kinds:
                message += f" Bounds details also lists {', '.join(other_kinds)}."
        elif self.calibration_required:
            message = "Jog to the reference and set machine origin before plotting."
        elif self.machine_position is None:
            message = "Plot paths within limits. Initial travel will be checked from the pen before Start."
        else:
            message = "Plot paths and travel from the reported pen position are within limits."
        self.bounds_var.set(message)
        self.bounds_label.configure(
            foreground="#fb923c"
            if self.issues or self.machine_error
            else COLORS["muted"]
        )
        self.details_button.configure(state=tk.NORMAL if self.issues else tk.DISABLED)
        self.update_start_button()

    def show_issues(self):
        dialog = tk.Toplevel(self.root)
        dialog.title(f"Preflight · {len(self.issues)} findings")
        body = ttk.Frame(dialog, padding=10)
        body.pack(fill=tk.BOTH, expand=True)
        output = tk.Text(body, width=78, height=16, wrap="word", padx=8, pady=8)
        scroll = ttk.Scrollbar(body, command=output.yview)
        output.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        output.pack(fill=tk.BOTH, expand=True)
        output.insert("end", "\n\n".join(i.description() for i in self.issues))
        output.configure(state=tk.DISABLED)

    def layout_dialog(self, title, help_text, fields, apply):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=help_text, wraplength=440, justify=tk.LEFT).grid(
            row=0, columnspan=2, sticky=tk.W, pady=(0, 10)
        )
        entries = []
        for row, (label, value) in enumerate(fields, 1):
            ttk.Label(body, text=label).grid(
                row=row, column=0, sticky=tk.W, padx=(0, 12)
            )
            entry = ttk.Entry(body, width=16)
            entry.insert(0, "" if value is None else str(value))
            entry.grid(row=row, column=1, pady=3)
            entries.append(entry)
        def submit():
            try:
                values = [float(e.get()) if e.get().strip() else None for e in entries]
                apply(values)
            except (ValueError, OSError) as exc:
                messagebox.showerror(title, str(exc), parent=dialog)
                return
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=len(fields) + 2, columnspan=2, sticky=tk.E, pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Apply", command=submit).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        dialog.bind("<Return>", lambda _event: submit())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        entries[0].focus_set()

    def open_machine_setup(self):
        rx, ry = self.machine.reference
        edges = self.machine.edges or (None,) * 4

        def apply(values):
            edges = values
            if any(v is None for v in edges) and any(v is not None for v in edges):
                raise ValueError("Enter all four frame edges or leave all four blank.")
            machine = layout.Machine(
                (rx, ry), None if edges[0] is None else tuple(edges)
            )
            machine.save()
            self.machine = machine
            self.machine_error = None
            self.refresh_layout()
            self.reset_preview_view()

        self.layout_dialog(
            "Machine setup",
            "Optional physical frame edges in millimetres from machine zero. "
            "Positive frame coordinates run right and down. Leave all four blank for no extra frame.",
            list(
                zip(
                    (
                        "Frame left · X min",
                        "Frame top · Y min",
                        "Frame right · X max",
                        "Frame bottom · Y max",
                    ),
                    edges,
                )
            ),
            apply,
        )

    def fitted_program(self, thickness):
        # Refit the originally opened geometry on every paper change so switching
        # orientation twice cannot accumulate turns or rounding.
        fitted = layout.fit_paper(self.paper_source, self.paper_var.get(), thickness)
        return replace(self.program, width=fitted.width, height=fitted.height,
                       origin_x=fitted.origin_x, origin_y=fitted.origin_y,
                       instructions=fitted.instructions, manual_placement=False)

    def change_paper(self, _event=None):
        try:
            self.rebuild_plot(self.fitted_program(self.pen_thickness))
        except ValueError as exc:
            self.paper_var.set(layout.default_paper(self.program))
            messagebox.showerror("Could not fit plot", str(exc), parent=self.root)
            return
        self.mark_dirty()
        self.refresh_color_table()
        self.reset_preview_view()
        self.update_run_details()

    def view_bounds(self):
        p = self.plot_program
        if p is None:
            points = [(0, 0), (layout.ANCHOR, layout.ADVISORY_DEPTH), layout.ORIGIN]
            if self.machine_position:
                points.append(self.machine_position)
            frame = self.machine.frame()
            if frame:
                points.extend((frame[:2], frame[2:]))
            xs, ys = zip(*points)
            return min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)
        l, t, r, b = self.plot_extent
        if self.context_var.get():
            # All view coordinates are page-local. The fixed machine therefore
            # shifts by minus the calibrated origin whenever the page moves.
            ox, oy = p.origin_x, p.origin_y
            xs = [0.0, p.width, l, r]
            ys = [0.0, p.height, t, b]
            physical = [(0, 0), (layout.ANCHOR, layout.ADVISORY_DEPTH), layout.ORIGIN]
            if self.machine_position is not None:
                physical.append(self.machine_position)
            frame = self.machine.frame()
            if frame:
                physical.extend((frame[:2], frame[2:]))
            xs.extend(x - ox for x, _ in physical)
            ys.extend(y - oy for _, y in physical)
            xs.extend(issue.point[0] for issue in self.issues)
            ys.extend(issue.point[1] for issue in self.issues)
            # Keep the page centered through calibration so a change of origin
            # visibly translates the machine outline relative to the sheet.
            cx, cy = p.width / 2, p.height / 2
            half_width = max(cx - min(xs), max(xs) - cx)
            half_height = max(cy - min(ys), max(ys) - cy)
            l, r = cx - half_width, cx + half_width
            t, b = cy - half_height, cy + half_height
        elif self.adjust_var.get():
            l, t = min(l, 0), min(t, 0)
            r, b = max(r, p.width), max(b, p.height)
        return l, t, max(1.0, r - l), max(1.0, b - t)

    def draw_preview(self):
        self.preview.delete("all")
        if self.plot_program is None and not self.context_var.get():
            return

        width = max(self.preview.winfo_width(), 100)
        height = max(self.preview.winfo_height(), 100)
        vx, vy, vw, vh = self.view_bounds()
        scale, left, top = preview_transform(
            width,
            height,
            vw,
            vh,
            self.preview_zoom,
            self.preview_pan_x,
            self.preview_pan_y,
        )
        p = self.plot_program
        dark_theme = self.dark_preview_var.get()
        context = self.context_var.get()

        def canvas_point(point):
            return left + (point[0] - vx) * scale, top + (point[1] - vy) * scale

        def machine_point(point):
            if p is None:
                return canvas_point(point)
            return canvas_point((point[0] - p.origin_x, point[1] - p.origin_y))

        def marker(coords, label, color, above=False):
            x, y = coords
            self.preview.create_line(x - 5, y, x + 5, y, fill=color, width=2)
            self.preview.create_line(x, y - 5, x, y + 5, fill=color, width=2)
            self.preview.create_text(
                x + 6,
                y + (-3 if above else 3),
                anchor="sw" if above else "nw",
                text=label,
                fill=color,
            )

        if context:
            for depth, color, label in (
                (layout.ORIGIN[1], "#35877e", "Top of travel"),
                (layout.ADVISORY_DEPTH, "#bf7d18", "Depth advisory"),
            ):
                y = machine_point((0, depth))[1]
                self.preview.create_line(0, y, width, y, fill=color, dash=(6, 4))
                self.preview.create_text(5, y-3, anchor="sw", text=f"{label} · {depth:g} mm", fill=color)
            for x_anchor, label in ((0, "Left spool"), (layout.ANCHOR, "Right spool")):
                x, y = machine_point((x_anchor, 0))
                self.preview.create_oval(x-5, y-5, x+5, y+5, fill="#35877e")
                self.preview.create_text(x, y+8, anchor="n", text=label,
                                         fill="#b3b9bf" if dark_theme else "#48555f")
                if self.machine_position is not None:
                    self.preview.create_line(x, y, *machine_point(self.machine_position), fill="#35877e")
            frame = self.machine.frame()
            if frame:
                self.preview.create_rectangle(
                    *machine_point(frame[:2]),
                    *machine_point(frame[2:]),
                    outline="#bf7d18",
                    dash=(8, 3),
                    width=2,
                )
            marker(machine_point(layout.ORIGIN), "Machine zero", "#ba7512", True)
            if self.machine_position:
                marker(machine_point(self.machine_position), "Pen", "#788287")
            if p is None:
                return
        if context or self.adjust_var.get():
            self.preview.create_rectangle(
                *canvas_point((0, 0)), *canvas_point((p.width, p.height)),
                outline="#3988cc", width=2,
            )

        if self.placement_drag is None:
            artwork_point = canvas_point
        else:
            def artwork_point(point):
                return canvas_point(self.pending_placement.point(point))

        point = (
            machine_point(self.machine_position)
            if context and self.machine_position
            else None
        )
        stroke_points = []
        invalid_moves = (
            {i.sequence for i in self.issues if i.opcode != "source line"}
            if context
            else set()
        )
        highlight_lines = []
        pen_color = "black"

        def flush_stroke():
            if len(stroke_points) < 2:
                stroke_points.clear()
                return
            coordinates = tuple(
                coordinate
                for screen_point in stroke_points
                for coordinate in screen_point
            )
            self.preview.create_line(*coordinates, fill=pen_color, width=2)
            stroke_points.clear()

        for seq, instruction in enumerate(self.plot_program.instructions[3:], 3):
            if (
                seq in invalid_moves
                and instruction.opcode in ("goto", "draw")
                and point is not None
            ):
                highlight_lines.append((*point, *artwork_point(instruction.arguments)))
            if instruction.opcode == "penswap":
                flush_stroke()
                label = instruction.arguments[0]
                pen_color = self.pen_display_colors.get(label, label)
            elif instruction.opcode == "goto":
                flush_stroke()
                target = artwork_point(instruction.arguments)
                if point is not None:
                    self.preview.create_line(
                        *point,
                        *target,
                        fill="#aeb4bd" if dark_theme else "#aaaaaa",
                        dash=(3, 4),
                    )
                point = target
            elif instruction.opcode == "draw":
                target = artwork_point(instruction.arguments)
                if point is not None:
                    if not stroke_points:
                        stroke_points.append(point)
                    stroke_points.append(target)
                point = target
            elif instruction.opcode in ("penup", "done"):
                flush_stroke()
            else:
                flush_stroke()
        flush_stroke()

        xmin, ymin, xmax, ymax = self.plot_extent
        if (xmin, ymin) == (xmax, ymax):
            x, y = artwork_point((xmin, ymin))
            self.preview.create_oval(x-3, y-3, x+3, y+3, fill="#9773ce", outline="")

        if context and self.placement_drag is None:
            marker(canvas_point((0, 0)), "Page origin", "#3988cc")
            for line in highlight_lines:
                self.preview.create_line(*line, fill="#e74c3c", width=2, dash=(5, 3))
            for x, y in {canvas_point(issue.point) for issue in self.issues}:
                self.preview.create_oval(
                    x - 4, y - 4, x + 4, y + 4, outline="#e74c3c", width=2
                )
            if self.issues:
                first = self.issues[0]
                marker(canvas_point(first.point), first.label, "#e74c3c", True)
            legend = "Blue · page"
            if self.machine.edges:
                legend += "     Amber · frame"
            self.preview.create_text(
                8,
                height - 5,
                anchor="sw",
                text=legend,
                width=width - 16,
                fill="#e5e7eb" if dark_theme else "#28333e",
            )

        if self.adjust_var.get():
            l, t, r, b = self.placement_extent
            x1, y1 = artwork_point((l, t))
            x2, y2 = artwork_point((r, b))
            # Leave a draggable interior even for a short line or a single dot.
            pad_x = max(0, (20 - (x2 - x1)) / 2)
            pad_y = max(0, (20 - (y2 - y1)) / 2)
            x1, x2 = x1 - pad_x, x2 + pad_x
            y1, y2 = y1 - pad_y, y2 + pad_y
            self.preview.create_rectangle(
                x1, y1, x2, y2, outline="#9773ce", dash=(4, 3), tags="placement-box"
            )
            self.handle_hits = []
            if (l, t) != (r, b):
                for px, py, corner, opposite in (
                    (x1, y1, (l, t), (r, b)),
                    (x2, y1, (r, t), (l, b)),
                    (x2, y2, (r, b), (l, t)),
                    (x1, y2, (l, b), (r, t)),
                ):
                    self.preview.create_rectangle(
                        px - 4,
                        py - 4,
                        px + 4,
                        py + 4,
                        fill="white",
                        outline="#6941a5",
                        tags="placement-handle",
                    )
                    self.handle_hits.append((px, py, corner, opposite))
            self.placement_box = (x1, y1, x2, y2)
            self.canvas_scale = scale
            self.preview.create_text(
                8,
                8,
                anchor="nw",
                text="Drag inside to move · drag a corner to scale",
                fill="#c0a6fb" if dark_theme else "#6941a5",
            )

    def cancel_preview_drag(self, _event=None):
        self.placement_drag = None
        self.pending_placement = layout.Placement()
        self.preview_drag_start = None
        self.draw_preview()

    def reset_preview_view(self):
        self.preview_zoom = 1.0
        self.preview_pan_x = 0.0
        self.preview_pan_y = 0.0
        self.cancel_preview_drag()

    def begin_preview_pan(self, event):
        if self.adjust_var.get() and not self.adjust_button.instate(["disabled"]):
            x1, y1, x2, y2 = self.placement_box
            if x1 - 5 <= event.x <= x2 + 5 and y1 - 5 <= event.y <= y2 + 5:
                handle = anchor = None
                for px, py, corner, opposite in self.handle_hits:
                    if abs(px - event.x) <= 5 and abs(py - event.y) <= 5:
                        handle, anchor = corner, opposite
                        break
                self.preview.focus_set()
                self.placement_drag = (
                    event.x,
                    event.y,
                    self.canvas_scale,
                    handle,
                    anchor,
                )
                return
        self.preview_drag_start = (
            event.x,
            event.y,
            self.preview_pan_x,
            self.preview_pan_y,
        )

    def update_preview_pan(self, event):
        if self.placement_drag is not None:
            self.pending_placement = self.drag_transform(event)
            self.draw_preview()
            return
        if self.preview_drag_start is None:
            return
        start_x, start_y, pan_x, pan_y = self.preview_drag_start
        self.preview_pan_x = pan_x + event.x - start_x
        self.preview_pan_y = pan_y + event.y - start_y
        self.draw_preview()

    def drag_transform(self, event):
        x, y, scale, handle, anchor = self.placement_drag
        return layout.Placement.from_drag(
            (event.x - x) / scale, (event.y - y) / scale, handle, anchor
        )

    def finish_preview_drag(self, event):
        self.preview_drag_start = None
        if self.placement_drag is None:
            return
        transform = self.drag_transform(event)
        self.placement_drag = None
        self.pending_placement = layout.Placement()
        if transform != self.pending_placement:
            self.rebuild_plot(transform.apply(self.program))
            self.mark_dirty()
            self.refresh_color_table()
            self.progress.configure(
                maximum=len(self.plot_program.instructions), value=0
            )
            self.update_run_details()
        self.draw_preview()

    def on_preview_wheel(self, event):
        if event.delta == 0:
            return "break"
        self.zoom_preview(event, 1.15 if event.delta > 0 else 1 / 1.15)
        return "break"

    def zoom_preview(self, event, factor):
        if self.plot_program is None or self.placement_drag is not None:
            return "break"
        _, _, vw, vh = self.view_bounds()
        (
            self.preview_zoom,
            self.preview_pan_x,
            self.preview_pan_y,
        ) = zoomed_preview_view(
            max(self.preview.winfo_width(), 100),
            max(self.preview.winfo_height(), 100),
            vw, vh,
            self.preview_zoom,
            self.preview_pan_x,
            self.preview_pan_y,
            event.x,
            event.y,
            factor,
        )
        self.draw_preview()
        return "break"

    def start(self, resume=False):
        if self.plot_program is None or self.worker is not None:
            return
        if self.machine_error or any(
            i.blocking and (not resume or i.opcode != "approach") for i in self.issues
        ):
            messagebox.showerror(
                "Plot preflight", self.bounds_var.get(), parent=self.root
            )
            return
        if self.machine_state_uncertain:
            messagebox.showerror(
                "Machine position uncertain",
                "Read the ESP32 position successfully before plotting or jogging "
                "again.",
                parent=self.root,
            )
            return
        port = self.port_var.get()
        if not port:
            messagebox.showerror("No serial port", "Select the ESP32 serial port.", parent=self.root)
            return
        if resume:
            if self.recovery_checkpoint is None:
                messagebox.showerror(
                    "No recovery point",
                    "There is no saved interrupted plot to resume.",
                    parent=self.root,
                )
                return
            if self.dirty or not self._recovery_matches_loaded_plot():
                messagebox.showerror(
                    "Recovery mismatch",
                    "The loaded APLT no longer matches the saved plot. Resume is "
                    "disabled to avoid sending a different program.",
                    parent=self.root,
                )
                return
            checkpoint = self.recovery_checkpoint
        else:
            if self.dirty:
                save_first = messagebox.askyesno(
                    "Save settings before plotting?",
                    "Save the APLT settings first? This lets the sender verify the "
                    "exact plot if a disconnect occurs.",
                    parent=self.root,
                )
                if not save_first or not self.save():
                    return
            if self.file_path is None:
                messagebox.showerror(
                    "Save the plot first",
                    "Save the APLT file before plotting so recovery can verify it.",
                    parent=self.root,
                )
                return
            checkpoint = {
                "source_path": os.path.abspath(self.file_path),
                "stream_digest": plot_digest(self.plot_program),
                "session_id": secrets.randbelow(0xFFFFFFFE) + 1,
                "next_sequence": 0,
                "instruction_count": len(self.plot_program.instructions),
            }

        if not self.stop_manual_worker():
            messagebox.showerror(
                "Manual control still active",
                "Wait for the current manual move to finish before plotting.",
                parent=self.root,
            )
            return

        self.worker = SenderWorker(
            port,
            self.plot_program,
            self.events,
            self.controls,
            self.checkpoint_path,
            checkpoint,
            resume=resume, machine=self.machine,
        )
        self.progress.configure(value=0)
        if resume:
            self.progress.configure(
                value=self.recovery_checkpoint["next_sequence"]
            )
        self.run_started_at = time.monotonic()
        self.current_instruction = None
        self.current_pen_label = None
        self.motion_percent = None
        self.open_button.configure(state=tk.DISABLED)
        self.port_box.configure(state=tk.DISABLED)
        self.refresh_button.configure(state=tk.DISABLED)
        self.start_button.configure(state=tk.DISABLED)
        self.resume_button.configure(state=tk.DISABLED)
        self.settings_button.configure(state=tk.DISABLED)
        self.save_button.configure(state=tk.DISABLED)
        self.save_as_button.configure(state=tk.DISABLED)
        self.pause_button.configure(state=tk.NORMAL)
        self.abort_button.configure(state=tk.NORMAL)
        self.color_tree.state(["disabled"])
        self.passes_spinbox.configure(state=tk.DISABLED)
        self.offset_entry.configure(state=tk.DISABLED)
        self.update_order_buttons()
        planned_seconds = estimate_plot_duration(self.plot_program)
        self.status_var.set(
            "Starting transfer; estimated machine time "
            f"{int(planned_seconds) // 60:02d}:{int(planned_seconds) % 60:02d} "
            "(pen changes excluded)"
        )
        self.update_run_details()
        self.update_manual_controls()
        self.worker.start()

    def _recovery_matches_loaded_plot(self):
        checkpoint = self.recovery_checkpoint
        return (
            checkpoint is not None
            and self.file_path is not None
            and os.path.abspath(self.file_path)
            == os.path.abspath(checkpoint["source_path"])
            and len(self.plot_program.instructions)
            == checkpoint["instruction_count"]
            and plot_digest(self.plot_program) == checkpoint["stream_digest"]
        )

    def toggle_pause(self):
        if self.worker is None:
            return
        if self.paused:
            self.controls.put("RESUME")
            self.status_var.set("Resuming…")
        else:
            self.controls.put("PAUSE")

    def on_space(self, _event):
        self.toggle_pause()
        return "break"

    def abort(self):
        if self.worker is not None:
            self.controls.put("ABORT")
            self.status_var.set("Aborting…")

    def poll_events(self):
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event == "manual_connected":
                if payload is self.manual_worker:
                    self.manual_connected = True
                    self.status_var.set("Manual control connected")
            elif event == "manual_position":
                worker, position, purpose = payload
                if worker is self.manual_worker:
                    self.machine_position = position
                    self.calibration_required = position is None
                    self.machine_state_uncertain = False
                    self.manual_action_pending = False
                    if purpose in ("jog", "calibrated"):
                        self.clear_recovery_checkpoint()
                    if position is None:
                        self.machine_position_var.set("Uncalibrated · jog to the reference and set machine origin")
                    else:
                        self.show_machine_position(position)
                    self.status_var.set({"calibrated": "Machine origin set", "jog": "Jog complete",
                                         "position": "Position read"}[purpose])
                    self.refresh_layout()
                    self.draw_preview()
            elif event == "manual_error":
                worker, payload, action = payload
                if worker is self.manual_worker:
                    self.manual_action_pending = False
                    self.manual_connected = False
                    if action is not None and action[0] == "JOG" and "jog-above-machine-origin" not in payload:
                        self.machine_state_uncertain = True
                        self.forget_position()
                        self.machine_position_var.set(
                            "Position uncertain; read position before continuing"
                        )
                        self.clear_recovery_checkpoint()
                    messagebox.showerror(
                        "Manual control failed", payload, parent=self.root
                    )
                    self.update_start_button()
            elif event == "manual_disconnected":
                if payload is self.manual_worker:
                    self.manual_worker = None
                    self.manual_connected = False
                    self.update_manual_controls()
            elif event == "calibration_required":
                self.forget_position()
                self.calibration_required = True
                self.machine_position_var.set("Uncalibrated · set machine origin")
                self.status_var.set("Jog to the reference and press Set machine origin before starting.")
                self.finish_worker()
            elif event == "preflight_failed":
                self.machine_position = payload
                self.show_machine_position(self.machine_position)
                self.context_var.set(True)
                self.refresh_layout()
                self.reset_preview_view()
                self.status_var.set("Preflight stopped the plot before START.")
                self.finish_worker()
                messagebox.showwarning("Plot preflight", self.bounds_var.get(), parent=self.root)
            elif event == "status":
                self.status_var.set(payload)
            elif event == "progress":
                complete, total = payload
                self.progress.configure(value=complete)
                self.status_var.set(f"Progress: {complete}/{total} instructions")
                self.motion_percent = None
                self.update_run_details()
            elif event == "motion_progress":
                sequence, percent = payload
                self.progress.configure(value=sequence + percent / 100.0)
                self.motion_percent = percent
                self.update_run_details()
            elif event == "instruction":
                sequence, instruction = payload
                if self.machine_position is not None:
                    self.forget_position()
                self.current_instruction = (sequence, instruction)
                if instruction.opcode == "penswap":
                    self.current_pen_label = instruction.arguments[0]
                self.motion_percent = None
                self.update_run_details()
            elif event == "paused":
                self.paused = True
                self.pause_button.configure(text="Resume (Space)")
                self.status_var.set("Paused at instruction boundary")
                self.update_run_details()
            elif event == "resumed":
                self.paused = False
                self.pause_button.configure(text="Pause (Space)")
                self.status_var.set("Running")
                self.update_run_details()
            elif event == "pen_swap":
                proceed = messagebox.askyesno(
                    "Replace pen",
                    f"Install the '{payload}' pen, then continue?",
                    parent=self.root,
                )
                self.controls.put("CONTINUE" if proceed else "ABORT")
            elif event == "complete":
                self.status_var.set("Plot complete")
                self.motion_percent = None
                self.update_run_details(complete=True)
                self.clear_recovery_checkpoint()
                self.finish_worker()
            elif event == "recovery_invalid":
                self.clear_recovery_checkpoint()
                self.status_var.set(
                    "Recovery refused: ESP32 session or sequence did not match."
                )
            elif event == "start_error":
                self.status_var.set("The plot could not start.")
                messagebox.showerror("Could not start plot", payload, parent=self.root)
                self.finish_worker()
            elif event == "error":
                if "serial" in payload.lower() or "no response" in payload.lower():
                    self.status_var.set("Serial connection problem; plot incomplete")
                elif "restarted" in payload.lower() or "session state changed" in payload:
                    self.status_var.set("ESP32 state mismatch; plot incomplete")
                elif "motion progress" in payload.lower():
                    self.status_var.set("Motion stalled; plot incomplete")
                else:
                    self.status_var.set("Plot incomplete")
                self.run_detail_var.set(
                    "Inspect the gondola, cable payout, and pen before restarting."
                )
                messagebox.showerror("Plot incomplete", payload, parent=self.root)
                self.finish_worker()

        if self.worker is not None:
            self.update_run_details()
        self.root.after(50, self.poll_events)

    def update_run_details(self, complete=False):
        if self.run_started_at is None:
            if self.program is None:
                self.run_detail_var.set("Load a file to see pen details.")
            else:
                plotted_layers = analyze_color_layers(self.plot_program)
                estimate = int(estimate_plot_duration(self.plot_program))
                self.run_detail_var.set(
                    f"{len(self.color_layers)} pens | "
                    f"{sum(layer.segment_count for layer in plotted_layers)} segments | "
                    f"{sum(layer.distance_mm for layer in plotted_layers):.1f} mm total drawing | "
                    f"about {estimate // 60:02d}:{estimate % 60:02d} machine time "
                    "(plus pen changes)"
                )
            return

        elapsed = max(0, int(time.monotonic() - self.run_started_at))
        elapsed_text = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
        durations = self.estimated_instruction_durations
        total_duration = sum(durations)
        progress_value = min(
            float(self.progress["value"]), float(len(durations))
        )
        completed_index = int(progress_value)
        completed_duration = sum(durations[:completed_index])
        if completed_index < len(durations):
            completed_duration += (
                durations[completed_index]
                * (progress_value - completed_index)
            )
        remaining_duration = max(0.0, total_duration - completed_duration)
        details = [f"Elapsed {elapsed_text}"]
        if complete:
            details.append("complete")
        elif remaining_duration > 0.5:
            remaining = int(remaining_duration)
            details.append(
                f"about {remaining // 60:02d}:{remaining % 60:02d} machine time remaining"
            )
        elif not complete:
            details.append("finishing")

        if self.current_instruction is not None:
            sequence, instruction = self.current_instruction
            description = instruction.opcode
            if instruction.opcode in ("goto", "draw"):
                x, y = instruction.arguments
                description += f" to ({x:g}, {y:g}) mm"
            details.append(
                f"instruction {sequence + 1}/{len(self.plot_program.instructions)}: "
                f"{description}"
            )
        if self.current_pen_label:
            details.append(f"pen {self.current_pen_label}")
        if self.motion_percent is not None:
            details.append(f"move {self.motion_percent:.0f}%")
        if self.paused:
            details.append("paused")
        self.run_detail_var.set(" | ".join(details))

    def finish_worker(self):
        self.recovery_checkpoint = self.load_recovery_checkpoint()
        self.worker = None
        self.paused = False
        self.open_button.configure(state=tk.NORMAL)
        self.settings_button.configure(state=tk.NORMAL)
        self.port_box.configure(state="readonly")
        self.refresh_button.configure(state=tk.NORMAL)
        self.pause_button.configure(text="Pause (Space)", state=tk.DISABLED)
        self.abort_button.configure(state=tk.DISABLED)
        self.color_tree.state(["!disabled"])
        self.passes_spinbox.configure(state="readonly")
        self.offset_entry.configure(state=tk.NORMAL)
        self.save_button.configure(
            state=tk.NORMAL if self.program is not None else tk.DISABLED
        )
        self.save_as_button.configure(
            state=tk.NORMAL if self.program is not None else tk.DISABLED
        )
        self.start_button.configure(
            state=(
                tk.NORMAL
                if self.plot_program is not None and self.port_var.get()
                else tk.DISABLED
            )
        )
        self.update_order_buttons()
        self.update_resume_button()
        self.update_start_button()
        if self.close_when_idle:
            self.root.after(200, self.root.destroy)

    def clear_recovery_checkpoint(self):
        try:
            self.checkpoint_path.unlink(missing_ok=True)
        except OSError as exc:
            self.status_var.set(f"Could not clear recovery checkpoint: {exc}")
        self.recovery_checkpoint = None
        if hasattr(self, "resume_button"):
            self.resume_button.configure(state=tk.DISABLED)

    def close(self):
        if not self.confirm_discard_changes():
            return
        if self.worker is not None:
            should_abort = messagebox.askyesno(
                "Plot in progress",
                "Abort the plot, wait for the pen to lift, then close?",
                parent=self.root,
            )
            if not should_abort:
                return
            self.close_when_idle = True
            self.controls.put("ABORT")
            return
        if self.manual_action_pending:
            messagebox.showinfo(
                "Manual move in progress",
                "Wait for the current jog to finish before closing.",
                parent=self.root,
            )
            return
        self.stop_manual_worker()
        self.root.destroy()


def main():
    root = tk.Tk()
    if serial is None:
        messagebox.showerror(
            "Missing dependency",
            "Install the host dependencies with:\n"
            "python3 -m pip install -r host/requirements.txt",
            parent=root,
        )
    ApltSender(root)
    root.mainloop()


if __name__ == "__main__":
    main()
