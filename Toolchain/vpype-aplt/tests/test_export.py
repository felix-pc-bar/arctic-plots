import unittest

import click
import vpype as vp

from vpype_aplt import export_document


def make_document(points, label="Red", page_size=(100, 60)):
	document = vp.Document(page_size=page_size)
	layer = vp.LineCollection([points])
	document.add(layer, 1)
	if label is not None:
		document.layers[1].set_property("vp_name", label)
	return document


class ApltExportTests(unittest.TestCase):
	def test_writes_origin_dimensions_and_initial_named_pen_swap(self):
		document = make_document([10 + 20j, 30 + 40j])

		result = export_document(document, (12.5, -4.0)).splitlines()

		self.assertEqual(
			result[:3],
			[
				"version 1.0",
				"dimensions 26.4583 15.875",
				"origin 12.5 -4",
			],
		)
		self.assertEqual(result[3], "goto 2.6458 5.2917")
		self.assertEqual(result[4], "penswap Red")
		self.assertEqual(result[-1], "done")

	def test_changes_pen_using_the_next_layer_name(self):
		document = make_document([10 + 20j, 30 + 40j])
		document.add(vp.LineCollection([[5 + 6j, 7 + 8j]]), 2)
		document.layers[2].set_property("vp_name", "Blue")

		result = export_document(document, (0.0, 0.0)).splitlines()

		self.assertEqual(
			result[3:],
			[
				"goto 2.6458 5.2917",
				"penswap Red",
				"draw 7.9375 10.5833",
				"penswap Blue",
				"goto 1.3229 1.5875",
				"draw 1.8521 2.1167",
				"done",
			],
		)

	def test_rejects_labels_outside_the_aplt_token_syntax(self):
		document = make_document([1 + 1j, 2 + 2j], label="light blue")

		with self.assertRaises(click.ClickException):
			export_document(document, (0.0, 0.0))

	def test_rejects_geometry_outside_the_declared_page(self):
		document = make_document([1 + 1j, 101 + 2j])

		with self.assertRaises(click.ClickException):
			export_document(document, (0.0, 0.0))

	def test_rejects_documents_without_drawable_paths(self):
		document = vp.Document(page_size=(100, 60))

		with self.assertRaises(click.ClickException):
			export_document(document, (0.0, 0.0))


if __name__ == "__main__":
	unittest.main()
