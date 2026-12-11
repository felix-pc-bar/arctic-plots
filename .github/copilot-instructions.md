# Copilot instructions

## Architecture

- `ESP-code/` contains the ESP32 plotter firmware, the Linux APLT sender, and the canonical format/protocol documentation in `ESP-code/docs/aplt-format.md`. Treat that format document as the source of truth when changing exporters, parsers, or sender behavior.
- `Toolchain/` contains the SVG/QGIS inputs and the `vpype-aplt` Python plugin. The intended conversion path is: prepare an SVG with one top-level group per pen/color and an `inkscape:label` on each group; `vpype read` imports those groups as layers and their labels as `vp_name`; `vpype-aplt` emits one APLT stream with a `penswap` for each named pen change; the sender validates, previews, and streams the file to the firmware.
- The exporter uses vpype's page dimensions and page-local coordinates in millimetres. SVG import coordinates already use the format's top-left origin with Y increasing downward. `origin X Y` is the machine-coordinate position of that page corner; it is not the SVG offset.

## SVG-to-APLT workflow

Install the local plugin from the repository root in the active Python environment:

```sh
python3 -m pip install -e Toolchain/vpype-aplt
```

Convert the example SVG (set `--origin` to the calibrated machine position for the page before plotting):

```sh
vpype read --quantization 0.1mm "Toolchain/APLT conversions/Source/Manchester_marathon_plot_exported.svg" linesort aplt --origin 0 0 "Toolchain/APLT conversions/Manchester_marathon_plot_exported.aplt"
```

Keep SVG pen-group labels to short single tokens using letters, digits, `_`, `.` or `-`; the firmware currently accepts labels up to 31 characters. Do not group by stroke color with `read --attr` for this workflow, because the group label is what supplies the APLT pen name. Review the generated file with the Linux sender's validation/preview before starting a plot.

## Build and verification

From `ESP-code/`, build or flash the firmware with PlatformIO:

```sh
pio run
pio run -t upload
```

Install the sender's Python dependencies and start its preview/sender UI from `ESP-code/`:

```sh
python3 -m pip install -r host/requirements.txt
python3 host/aplt_sender.py
```

The vpype exporter tests use `unittest`. After installing `vpype-aplt` and its `vpype` dependency, run them from `Toolchain/vpype-aplt/`:

```sh
python -m unittest discover -s tests
python -m unittest tests.test_export.ApltExportTests.test_writes_origin_dimensions_and_initial_named_pen_swap
```

## Code conventions

- Preserve the plugin's tab-indented Python style.
- Pen swaps come from vpype layer names (`vp_name`), not SVG stroke-color values. APLT pen labels are format tokens, not CSS colors.
- Keep APLT output aligned with the canonical spec: the header includes `version`, `dimensions`, and `origin`; the first plot instruction is `goto`; coordinates stay within the page; and instruction lines remain at most 150 characters.
