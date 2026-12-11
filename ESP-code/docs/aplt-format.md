# APLT file format and serial plotting

APLT is a UTF-8, line-oriented text format. Coordinates, dimensions, and the
canvas origin are in millimetres. Blank lines and text following `#` are
ignored. A command line is limited to 150 characters.

## Version 1.0

Each file starts with these three lines, in order:

```text
version 1.0
dimensions <width-mm> <height-mm>
origin <machine-x-mm> <machine-y-mm>
```

`dimensions` is the page size. Plot coordinates are local to the page:
`(0, 0)` is its top-left, X increases right, and Y increases down. `origin`
places that top-left in machine coordinates, where the left cable exit is
`(0, 0)` and the right cable exit is `(anchor spacing, 0)`. This explicit
offset lets files of different physical sizes use the same coordinate
convention. Plot points must lie within the declared page rectangle.

These are real millimetres, not a scale hint: `dimensions 297 420` describes
an A3 page, and a point at `goto 297 420` is 297 mm right and 420 mm down from
the page origin. The sender fits artwork to the selected physical sheet before streaming.
Zoom and pan affect the display only.

Optional sender preferences follow `origin`, before plot instructions:

```text
penorder blue
penorder black
preview dark
thickness blue 5 0.2
thickness black 1 0.2
motion 6 12 50
penconfig 20 80 120 400
```

`penorder <label>` may appear once per pen; its line order is the plotting
order. `preview` is `light` or `dark` and affects only the sender GUI.
`thickness <label> <passes> <offset-mm>` sets repeated, centered passes for
that pen's continuous strokes. Passes must be 1–32; an omitted thickness
setting defaults to one pass with a 0.2 mm offset. For five passes at 0.2 mm,
the centerlines span 0.8 mm, plus the pen's own mark width. Offsets follow the
whole polyline with joined corners; very sharp corners use a bevel. The layout preview marks any offset path that leaves the page and blocks Start. These preferences are saved
by the GUI but are interpreted by the Linux sender, not the ESP parser.

`motion <speed-mm-s> <acceleration-mm-s2> <jerk-mm-s3>` sets per-move
trajectory limits. Speed accepts finite values of at least 0.1 mm/s with no configured
upper bound. Acceleration accepts 0.1–500 mm/s² and jerk accepts
0.1–2000 mm/s³. The GUI shows an advisory for estimated motor rates above
800 steps/s. The ESP attempts the requested rate subject to pulse timing
and the hardware's ability to follow the trajectory.
`penconfig <up-angle> <down-angle> <slew-deg-s> <settle-ms>` configures the
servo endpoints, one-degree-at-a-time slew (20–360°/s), and settling delay
(0–3000 ms). Angles must be distinct and within 0–180 degrees. The firmware
waits for the servo to finish moving and settle before moving the gondola, so
pen transitions happen stationary; synchronized in-motion lowering is
intentionally not supported.

The supported instructions are:

| Instruction | Meaning |
| --- | --- |
| `goto x y` | Lift the pen, then move to the page coordinate. |
| `draw x y` | Lower the pen, then draw from the current point to this coordinate. |
| `penup` | Lift the pen without moving. |
| `penswap label` | Lift the pen and wait for the sender to prompt for that pen. Labels are one token (letters, digits, `_`, `.` and `-`). |
| `done` | Lift the pen and finish. Must be the final instruction. |

The first plot instruction must be `goto`. `draw` implicitly lowers the pen;
`goto` and `penswap` implicitly lift it. A `penswap` leaves the gondola at its
current position, so the next `draw` continues from that point unless a
`goto` moves elsewhere.

Example:

```text
version 1.0
dimensions 100 80
origin 197.5 345.9
goto 10 10
draw 90 10
draw 90 70
draw 10 70
draw 10 10
penswap blue
goto 20 20
draw 80 60
done
```

The [100 mm stress test](../examples/stress-test-100mm.aplt) contains parallel
lines, an 8-turn polyline spiral, and a zig-zag over three pens. It exercises
pen changes, repeated goto/draw strokes, preview rendering, and progress
reporting inside a 100 × 100 mm canvas. It uses conservative motion settings,
but its example machine origin must still be checked/calibrated for your
plotter before running. Start with the pen up or a small supervised test if
you have not verified that origin.

## Streaming protocol

The Linux sender validates the complete file before opening a plot, renders a
preview, and streams one instruction at a time over USB serial. The ESP
acknowledges each instruction only after its motion or interaction completes;
reports motion percentage during long moves;
the entire file is never buffered on the ESP. The line protocol uses 115200
baud and `\n` line endings:

- `HELLO` / `READY APLT/3`
- `CONFIG <speed> <acceleration> <jerk> <up-angle> <down-angle> <slew> <settle-ms>` /
  `CONFIGURED` applies saved settings before a new job
- `PING` / `PONG <IDLE|READY|BUSY|PAUSED|ABORTING> <next-sequence> <session-id>` lets
  the sender detect a lost connection, restarted device, or instruction-state mismatch
- `SET_ORIGIN` / `CALIBRATED <x> <y>` establishes the physical reference while idle.
  Before calibration, position reads and completed jogs report `UNCALIBRATED`.
- `POSITION` / `POSITION <x> <y>` reports the idle gondola position in machine
  millimetres, estimated from the firmware's step counts
- `JOG <dx> <dy>` / `JOGGING` starts a relative idle-only move; `JOGGED <x> <y>`
  reports the resulting position. Jog distance is limited to 100 mm per move,
  with positive X moving left and positive Y moving up. The pen lifts first.
  Once calibrated, jogs stop at the upper travel boundary.
- `START <instruction-count> <session-id>` / `STARTED`
- `ATTACH <session-id>` / `ATTACHED <state> <next-sequence>` reconnects to the
  same still-running firmware job without replaying an acknowledged command
- `CMD <sequence> <aplt-line>` / `ACK <sequence>`
- `PEN_SWAP <sequence> <label>` / host sends `CONTINUE` after the user replaces
  the pen
- `PAUSE` pauses at the next instruction boundary; `RESUME` continues
- `ABORT` stops step pulses immediately, then reports `ABORTED` after the pen
  has lifted and settled
- final `done` is acknowledged as `COMPLETE <sequence>`
- errors are reported as `ERROR <sequence> <reason>`

The sender uses a dark application theme, a large GTK file chooser backed by
the desktop portal when Zenity is installed (with Tk's chooser as fallback),
progress, preview, serial-port selection, pen-swap dialogs,
pause/resume/abort controls, manual XY jogging, and a control to calibrate the machine origin. Reported coordinates are based on
step counts and are not sensor feedback. Its pen table reports segments, strokes, and
draw distance for each label; moving rows changes the order in which the
sender groups and plots those pens. The selected pen's pass count and offset
can be adjusted in the GUI. Each stroke is repositioned with the pen up, and
the sender prompts for each pen, including the first. The preview background,
including the page area, can be toggled between dark and light; black ink is
shown in a light neutral shade on the dark preview for contrast. Save and Save
As persist the pen order, preview theme, and thickness settings in the APLT
file. Saving writes canonical formatting; comments, blank lines, and original
whitespace are not preserved. An asterisk by the filename marks unsaved
preferences. Scroll over the preview to zoom around the pointer, drag to pan,
and choose **Reset view** to fit the selected layout again. View changes never alter
machine coordinates.
While running, the sender shows the current instruction, pen, move percentage,
elapsed time, and a rough remaining-time estimate. Space toggles pause/resume.
The motion-time estimate uses the configured quintic trajectory and servo
timings; it excludes initial positioning uncertainty, computer/serial delay,
and user time for pen changes, so it is an estimate rather than a promise.
A pause finishes the current instruction first, so it stops at a jerk-limited
segment boundary. Abort stops step pulses immediately (without controlled
deceleration) and waits for the pen servo to lift and settle before confirming.

The sender checks the serial link with periodic heartbeats while waiting for
instructions, pen changes, or resume. A missing response or unexpected device
session state stops the sender and reports that the plot may be incomplete.
`IDLE` means no program is active, `READY` means it is waiting for the next
instruction, `BUSY` means it is executing one, and `PAUSED` means it is waiting
for resume.

### Layout, calibration and bounds

After every reset, jog to the centreline 320 mm below the spool exits and
press **Set machine origin**. The GUI prefers an available `ttyACM*` device
when choosing the initial port. The ESP requires calibration before a plot.

Choose **A4 portrait**, **A4 landscape**, **A3 portrait**, or **A3 landscape**.
The sender centres the sheet between the spools with its top edge at machine
zero. On opening a file it recognises A4/A3 dimensions and otherwise defaults
to A4 in the source page orientation. It centres and uniformly scales the move
extent, rotates it clockwise when the sheet fits better that way, and reserves
space for multi-pass pen offsets. Save As keeps the fitted copy separately.

Select **Adjust position & scale** to show the artwork’s bounding box. Drag
inside to move it or drag a corner to scale proportionally around the opposite
corner. Drag outside to pan. Release to apply and recheck the bounds, or press
Escape during a drag to cancel. Turning adjustment off hides the controls.
Saving a manual placement writes the transformed coordinates and the sender
preference `placement manual` so reopening keeps the layout. Choosing another
sheet fits the artwork to that sheet again.

In the main window, **Ctrl+Arrow** jogs in the arrow’s physical direction
using the same step size and availability as the jog buttons.

The contextual preview shows both spool exits, cables to the last reported
pen position, machine zero, and the sheet and plot outlines. Plot targets
above machine zero are blocked. Pen travel deeper than 800 mm below the exits
gets an advisory. **Machine setup** can additionally enforce user-specified
frame edges. **Bounds details** lists coordinates and affected instructions.

For a new job, the sender requests a fresh ESP position on the plotting
connection and checks travel to the first point before sending `START`.
The pen may approach from outside the page while remaining inside the machine
workspace. Recovery attaches to the existing job at its saved instruction.
Use the sender and firmware built from matching machine settings in
`include/PlotterLimits.def`. Preflight uses the planned paths and reported
step counts. Cable calibration, slip, and missed steps still affect the
physical position.

### Disconnect recovery

Before plotting, the sender requires the APLT (including the selected order and
settings) to be saved. It writes an atomic checkpoint to
`$XDG_STATE_HOME/aplt-sender/active-job.json`, or
`~/.local/state/aplt-sender/active-job.json` when `XDG_STATE_HOME` is unset.
The checkpoint contains the source path, a digest of the exact generated plot,
the session ID, and the next instruction sequence; it is updated before
advancing to another command. The source APLT is not copied into this file.

If USB disconnects while the ESP32 remains powered, reconnect and open the
same saved APLT. The sender enables **Resume saved plot** only when the file,
generated instruction stream, and saved checkpoint match. The firmware reports
its session and sequence; the sender waits for any in-flight instruction to
finish and resumes at a boundary, never intentionally replaying the
unacknowledged command. If the ESP32 reset, the token or sequence differs, or
the file changed, resume is refused. Inspect cable payout and gondola position
and re-establish the machine's physical position before starting a new plot:
there are no encoders or automatic homing, so software cannot safely recover
position after a reset or manual movement. Keep the ESP32 powered and do not
move the gondola during a USB reconnect.

## Motion and machine safety

Each plotted segment follows a rest-to-rest quintic XY trajectory. The ESP
updates the two cable step targets every millisecond. The configured speed,
acceleration, and jerk default to 200 mm/s, 500 mm/s², and 2000 mm/s³.
Jog commands use positive X for left and positive Y for up and permit up to
100 mm per command. The 800 mm depth advisory and the 800 steps/s rate
advisory concern different quantities. Both allow plotting to proceed.
See [geometry and payout calibration](pen-control.md) for the measured
dimensions and the steps-per-millimetre correction.

The pen servo signal is assigned to GPIO 7, separate from the step/dir pins.
The default angles (20 degrees up, 80 down) and settle delay are starting
values; adjust them after connecting the servo. Power the servo from an
appropriate supply and connect its ground to ESP32 ground.

## Linux sender setup

Install the host dependencies and launch the preview/sender:

```sh
python3 -m pip install -r host/requirements.txt
python3 host/aplt_sender.py
```

On distributions that package Tk separately, install the `python3-tk` system
package as well. On Arch Linux, install Tk and the larger desktop file picker:

```sh
sudo pacman -S tk zenity xdg-desktop-portal-gtk
```

Tk remains the fallback if Zenity is not installed. Choose the ESP32 USB serial
port, load an `.aplt` file, and press **Start**. Save the file before plotting;
the sender requires this to make disconnect recovery verifiable.

The device must be built and flashed with PlatformIO from this project:

```sh
pio run -e esp32-c3 -t upload
```
