
import math
import re

import click
import vpype as vp
import vpype_cli


APLT_VERSION = 1.0
PX_PER_MM = vp.convert_length("mm")
MAX_LINE_LENGTH = 150
MAX_PEN_LABEL_LENGTH = 31


def fmt(value):
	"""Format a coordinate without unnecessary trailing zeroes."""
	return f"{value:.4f}".rstrip("0").rstrip(".")


def get_layer_label(layer):
	"""Return a layer's APLT pen label, if it has one."""
	label = layer.property("vp_name")

	if label is None:
		return None

	label = str(label)
	if (
		len(label) > MAX_PEN_LABEL_LENGTH
		or re.fullmatch(r"[A-Za-z0-9_.-]+", label) is None
	):
		raise click.ClickException(
			f"Invalid APLT pen label {label!r}; use 1-31 letters, digits, "
			"underscores, dots, or hyphens."
		)

	return label


def export_document(document: vp.Document, origin: tuple[float, float]) -> str:
	"""Serialize a vpype document as an APLT 1.0 file."""
	origin_x, origin_y = origin
	if not all(math.isfinite(value) for value in origin):
		raise click.ClickException("Invalid machine origin.")

	# Determine page dimensions and the source-coordinate offset.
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

		if not math.isfinite(x) or not math.isfinite(y):
			raise click.ClickException("Invalid coordinate.")
		if not 0 <= x <= width_mm or not 0 <= y <= height_mm:
			raise click.ClickException(
				"Plot coordinates must lie within the declared page."
			)

		return x, y

	lines = []

	def add_line(line):
		if len(line) > MAX_LINE_LENGTH:
			raise click.ClickException("APLT instruction exceeds 150 characters.")
		lines.append(line)

	add_line(f"version {APLT_VERSION}")
	add_line(f"dimensions {fmt(width_mm)} {fmt(height_mm)}")
	add_line(f"origin {fmt(origin_x)} {fmt(origin_y)}")

	current_label = None
	started = False
	for layer_id in sorted(document.layers):
		layer = document.layers[layer_id]

		if not layer:
			continue

		label = get_layer_label(layer)

		for line in layer:
			if len(line) < 2:
				continue

			points = [convert_point(p) for p in line]

			x, y = points[0]
			if not started:
				add_line(f"goto {fmt(x)} {fmt(y)}")
				started = True
				if label is not None:
					add_line(f"penswap {label}")
					current_label = label
			else:
				if label is not None and label != current_label:
					add_line(f"penswap {label}")
					current_label = label
				add_line(f"goto {fmt(x)} {fmt(y)}")

			for x, y in points[1:]:
				add_line(f"draw {fmt(x)} {fmt(y)}")

	if not started:
		raise click.ClickException("Cannot export a document with no drawable paths.")

	add_line("done")
	return "\n".join(lines) + "\n"


@click.command()
@click.argument("output", type=click.File("w"))
@click.option(
	"--origin",
	nargs=2,
	type=float,
	default=(0.0, 0.0),
	metavar="X Y",
	help="Machine coordinates of the page's top-left corner in millimetres.",
)
@vpype_cli.global_processor
def aplt(document: vp.Document, output, origin: tuple[float, float]):
	"""Export the current vpype document to APLT."""
	output.write(export_document(document, origin))
	return document


aplt.help_group = "Output"