# Polargraph geometry and calibration

The two line exits are 490 mm apart. The machine origin is on their centreline,
320 mm vertically below the exits. Geometry, payout scale, and the 800 mm
advisory depth are shared between firmware and preview in
[PlotterLimits.def](../include/PlotterLimits.def).

After every firmware reset, jog the pen to the origin and press **Set machine
origin**. This records zero steps on both motors and assigns each taut cable
the length `hypot(245, 320)` mm. Before calibration the ESP allows relative
jogging using the nominal geometry and reports its position as unknown.
Reopening the sender or serial port preserves calibration while the ESP stays
powered. A reset invalidates both calibration and the active job.

Facing the plotter, positive jog X is left and positive jog Y is up. The GUI
reports pen position in these axes from machine zero. Internally, cable
kinematics and APLT page headers use right/down coordinates from the left
line exit. Page coordinates run right/down from the top-left of the sheet.

The firmware converts each sample of a straight XY trajectory to absolute
left and right pulse targets. It acknowledges a move after both counters
reach the rounded endpoint. This models each cable as running directly to
the gondola reference point. Step counts cannot measure slip, changes of
winding radius, or an offset between the cable attachment and the pen tip.

The provisional payout scale of 0.25 halves the pulses per millimetre from
the previous 0.5 setting. The observed 50 mm jogs moved 100 mm vertically
and 94–96 mm horizontally before origin calibration. To verify the new scale,
calibrate at the reference, mark the pen position, jog 50 mm down and back,
then measure a horizontal out-and-back. Record displacement in both axes.
For a consistent scale error, multiply the payout scale by commanded travel
divided by measured travel. Different errors across directions or positions
call for separate cable-payout and attachment geometry measurements.
