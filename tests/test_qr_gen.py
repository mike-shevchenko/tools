"""Tests for qr-gen.py. Run from the repository root as "python -m unittest discover tests"."""
# Written with the help of Kimi.

import contextlib
import importlib.util
import io
import os
import shutil
import tempfile
import unittest

try:
    import qrcode  # noqa: F401
    from PIL import Image
except ImportError:
    Image = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SPEC = importlib.util.spec_from_file_location("qr_gen", os.path.join(ROOT, "qr-gen.py"))
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)

URL = "HTTPS://MUSEUM.COMPUTER/RE/AGAT-DISK-HUB"


class QrGenTest(unittest.TestCase):
    """A test with a folder of its own, and the tool run as from the command line."""

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)

    def path(self, name):
        return os.path.join(self.directory, name)

    def run_tool(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                status = tool.main(list(args))
            except SystemExit as error:
                status = error.code
        return status, " ".join(output.getvalue().split())

    def generate(self, name, *args):
        path = self.path(name)
        status, output = self.run_tool("-o", path, *args)
        self.assertEqual(status, 0, output)
        return path, output

    def test_installer_writes_hyphenated_wrappers(self):
        status, output = self.run_tool("install", self.directory)
        self.assertEqual(status, 0, output)
        for name in ("qr-gen", "qr-gen.cmd"):
            path = self.path(name)
            self.assertTrue(os.path.isfile(path), name)
            with open(path, encoding="utf-8") as handle:
                self.assertIn("qr-gen.py", handle.read())
        self.assertFalse(os.path.exists(self.path("qr-gen-venv")))

    def test_installer_dry_run_writes_nothing(self):
        status, output = self.run_tool("install", self.directory, "--dry-run")
        self.assertEqual(status, 0, output)
        self.assertIn("Dry run", output)
        self.assertEqual(os.listdir(self.directory), [])

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_automatic_uses_smallest_version_and_strongest_ec(self):
        path, output = self.generate("hello.png", "--size", "8", "HELLO")
        self.assertIn("QR version: 1", output)
        self.assertIn("Error correction: H", output)
        self.assertIn("Encoding: alphanumeric", output)
        self.assertIn("Module size: 0.275862 mm", output)
        with Image.open(path) as image:
            self.assertEqual(image.size, (29, 29))
            self.assertAlmostEqual(image.info["dpi"][0], 92.075, places=2)
            self.assertEqual(image.convert("L").getpixel((0, 0)), 255)

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_automatic_url_matches_explicit_version_and_ec(self):
        automatic, output = self.generate("automatic.png", "--size", "8", URL)
        self.assertIn("QR version: 2", output)
        self.assertIn("Error correction: L", output)
        self.assertIn("Module size: 0.242424 mm", output)
        explicit, _ = self.generate(
            "explicit.png", "--size", "8", "--version", "2", "--ec", "L", URL)
        with Image.open(automatic) as first, Image.open(explicit) as second:
            self.assertEqual(first.size, (33, 33))
            self.assertEqual(first.convert("L").tobytes(), second.convert("L").tobytes())
            self.assertAlmostEqual(first.info["dpi"][0], 104.775, places=2)

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_only_version_given_selects_strongest_ec(self):
        _path, output = self.generate("version.png", "--version", "2", "HELLO")
        self.assertIn("QR version: 2", output)
        self.assertIn("Error correction: H", output)

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_only_ec_given_selects_smallest_version(self):
        _path, output = self.generate(
            "ec.png", "--ec", "Q", "MUSEUM.COMPUTER/RE/AGAT-DISK-HUB")
        self.assertIn("QR version: 3", output)
        self.assertIn("Error correction: Q", output)

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_scale_border_inversion_and_physical_size(self):
        path, output = self.generate(
            "custom.png", "--size", "10", "--version", "2", "--ec", "M",
            "--border", "2", "--scale", "3", "--invert", "HELLO")
        self.assertIn("PNG dimensions: 87 x 87", output)
        self.assertIn("Module size: 0.344828 mm", output)
        with Image.open(path) as image:
            self.assertEqual(image.size, (87, 87))
            self.assertEqual(image.convert("L").getpixel((0, 0)), 0)
            self.assertAlmostEqual(image.info["dpi"][0], 220.98, places=2)

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_overwrite_saves_output_and_replaces_previous_backup(self):
        path, _ = self.generate("overwrite.png", "HELLO")
        with open(path, "rb") as handle:
            old_output = handle.read()
        backup = path + ".BAK"
        self.assertFalse(os.path.exists(backup))
        with open(backup, "wb") as handle:
            handle.write(b"stale backup")

        status, output = self.run_tool("-o", path, "GOODBYE")
        self.assertEqual(status, 0, output)
        with open(backup, "rb") as handle:
            self.assertEqual(handle.read(), old_output)
        with open(path, "rb") as handle:
            self.assertNotEqual(handle.read(), old_output)
        with Image.open(path) as image:
            self.assertEqual(image.size, (29, 29))

    @unittest.skipIf(Image is None, "qr-gen needs qrcode and Pillow")
    def test_data_that_does_not_fit_is_an_error(self):
        path = self.path("overflow.png")
        status, output = self.run_tool(
            "--version", "1", "--ec", "H", "-o", path, "THIS DOES NOT FIT VERSION 1 H")
        self.assertEqual(status, 2, output)
        self.assertIn("does not fit", output)
        self.assertFalse(os.path.exists(path))

    def test_version_outside_the_qr_range_is_an_error(self):
        status, output = self.run_tool("--version", "41", "HELLO")
        self.assertEqual(status, 2, output)
        self.assertIn("between 1 and 40", output)


if __name__ == "__main__":
    unittest.main()
