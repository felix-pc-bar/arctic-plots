
import math

import click
import vpype as vp
import vpype_cli


APLT_VERSION = 1.0
PX_PER_MM = vp.convert_length("mm")


def fmt(value):
	"""Format a coordinate without unnecessary trailing zeroes."""
	return f"{value:.4f}".rstrip("0").rstrip(".")


def get_layer_colour(layer):
	"""Return the layer colour as a whitespace-free hex string."""
	colour = layer.property("vp_color")

	if colour is None:
		return None

	if isinstance(colour, vp.Color):
		return colour.as_rgb_hex()

	return str(colour).replace(" ", "")


@click.command()
@click.argument("output", type=click.File("w"))
@click.option(
	"--flip-y",
	is_flag=True,
	help="Invert Y coordinates relative to the canvas height."
)
@vpype_cli.global_processor
def aplt(document: vp.Document, output, flip_y: bool):
	"""Export the current vpype document to APLT."""

	# Determine canvas dimensions.
	if document.page_size is not None:
		width_px, height_px = document.page_size
		offset_x = 0.0
		offset_y = 0.0
	else:
		bounds = document.bounds()

		if bounds is None:
			raise click.ClickException(
				"Cannot determine canvas size: document is empty."
			)

		min_x, min_y, max_x, max_y = bounds

		width_px = max_x - min_x
		height_px = max_y - min_y

		offset_x = min_x
		offset_y = min_y

	if not all(
		math.isfinite(v) and v > 0
		for v in (width_px, height_px)
	):
		raise click.ClickException("Invalid canvas dimensions.")

	width_mm = width_px / PX_PER_MM
	height_mm = height_px / PX_PER_MM

	def convert_point(point):
		x = (point.real - offset_x) / PX_PER_MM
		y = (point.imag - offset_y) / PX_PER_MM

		if flip_y:
			y = height_mm - y

		if not math.isfinite(x) or not math.isfinite(y):
			raise click.ClickException("Invalid coordinate.")

		return x, y

	# File header.
	output.write(f"version {APLT_VERSION}\n")
	output.write(
		f"dimensions {fmt(width_mm)} {fmt(height_mm)}\n"
	)

	current_colour = None

	# Export geometry.
	for layer_id in sorted(document.layers):
		layer = document.layers[layer_id]

		if not layer:
			continue

		colour = get_layer_colour(layer)

		if colour is not None and colour != current_colour:
			output.write(f"penswap {colour}\n")
			current_colour = colour

		for line in layer:
			if len(line) < 2:
				continue

			points = [convert_point(p) for p in line]

			# Move to stroke start (pen up).
			x, y = points[0]
			output.write(f"goto {fmt(x)} {fmt(y)}\n")

			# Draw stroke.
			for x, y in points[1:]:
				output.write(f"draw {fmt(x)} {fmt(y)}\n")

			output.write("penup\n")

	output.write("done\n")

	return document


aplt.help_group = "Output"