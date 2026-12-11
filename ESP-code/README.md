# arctic-plots
Source code for a polargraph pen plotter.

The ESP32 firmware streams and plots APLT files over USB serial. See
[docs/aplt-format.md](docs/aplt-format.md) for the file format, sender setup,
serial protocol, and motion limits. The underlying kinematics and machine
calibration notes are in [docs/pen-control.md](docs/pen-control.md).

After each firmware reset, jog the pen to the centreline **320 mm below the
spool exits** and press **Set machine origin**. The measured exit spacing is
**490 mm**. Choose an A4 or A3 sheet and its orientation. The sender centres
the page at the reference, rotates and fits the artwork, and previews the
gondola relative to both spools. The default port preference is `ttyACM*`.

Geometry and the provisional jog payout scale are in
[include/PlotterLimits.def](include/PlotterLimits.def). The **800 mm** depth
below the exits is advisory. [Calibration and measurement guide](docs/pen-control.md)

## Standalone hardware tests

From this directory, build and flash one test at a time:

```sh
pio run -e servo-test -t upload
pio run -e circle-test -t upload
pio run -e motor1-rotation-test -t upload
```

The `servo-test` firmware uses the production pen-servo signal pin, GPIO 7,
and continuously sweeps between the current 20-degree up and 80-degree down
settings.
Connect the servo signal wire to GPIO 7, servo power to a supply appropriate
for the servo, and servo ground to that supply's ground and ESP32 GND. Do not
power the servo from the ESP32 3.3 V pin. The test only sweeps the configured
range; supervise the first movement and disconnect power if the linkage binds.

The `circle-test` firmware is the original small 2 mm-radius, 30-second circle
test. Before flashing it, place the gondola at the configured initial cable
lengths and verify the spool calibration, motor directions, and workspace
limits. Without encoders or homing, the firmware cannot detect missed steps or
manual movement.

The `motor1-rotation-test` sends 6,400 step pulses to motor 1 (half of
200 full steps × 1 configured microstep × the current 64× command scale).
It runs once after a 3-second delay, at a limited pulse rate, without a return
move. Secure or disconnect the gondola load first: on the configured 70 mm
spool, half a turn corresponds to roughly 110 mm of cable payout.
