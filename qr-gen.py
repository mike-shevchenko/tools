#!/usr/bin/env python3
"""Generate a PNG QR code with a specified physical size.

With automatic parameters, the smallest version that holds the data is selected, followed by
the strongest error-correction level that still fits that version. The size includes the quiet
zone. PNG DPI metadata preserves that size for tools such as ki png2fp. An existing output file
is copied to a .BAK file before it is overwritten, replacing any earlier backup.

Examples:
    qr-gen --size 8 --version 2 --ec L -o project.png HTTPS://EXAMPLE.COM/PROJECT
    qr-gen --size 8 -o automatic.png HTTPS://EXAMPLE.COM/PROJECT
    python qr-gen.py install C:/Programs
"""
# Written with the help of Kimi.

import argparse
import os
from pathlib import Path
import shutil
import stat
import sys

EC_STRENGTH = ("H", "Q", "M", "L")


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def nonnegative_int(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def positive_float(value):
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def qr_version(value):
    number = int(value)
    if not 1 <= number <= 40:
        raise argparse.ArgumentTypeError("must be between 1 and 40")
    return number


def argument_parser():
    parser = argparse.ArgumentParser(
        prog="qr-gen",
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data", metavar="DATA", help="text to encode")
    parser.add_argument("--size", type=positive_float, default=8.0, metavar="MM",
        help="overall size including the quiet zone, in millimeters (default: %(default)s)")
    parser.add_argument("--ec", type=str.upper, choices=("L", "M", "Q", "H"),
        help="error correction; default: strongest level fitting the selected version")
    parser.add_argument("--version", type=qr_version,
        help="QR version 1-40; default: smallest version that fits the data")
    parser.add_argument("-o", "--output", default="qr.png", metavar="PNG",
        help="output filename (default: %(default)s)")
    parser.add_argument("--border", type=nonnegative_int, default=4, metavar="MODULES",
        help="quiet-zone width in modules (default: %(default)s)")
    parser.add_argument("--scale", type=positive_int, default=1, metavar="PIXELS",
        help="pixels per module (default: %(default)s)")
    parser.add_argument("--invert", action="store_true",
        help="swap the foreground and background colors")
    return parser


def install(argv):
    parser = argparse.ArgumentParser(
        prog="qr-gen install", description="Install the qr-gen and qr-gen.cmd wrappers.")
    parser.add_argument("directory", help="directory on PATH in which to write the wrappers")
    parser.add_argument("-n", "--dry-run", action="store_true")
    args = parser.parse_args(argv)

    directory = Path(args.directory).resolve()
    if not directory.is_dir():
        parser.error(f"not a directory: {directory}")
    script = Path(__file__).resolve()
    shell = directory / "qr-gen"
    batch = directory / "qr-gen.cmd"

    print(f"Wrappers: {shell} and {batch}")
    print(f"Script: {script}")
    if args.dry_run:
        print("Dry run, nothing written.")
        return 0

    script_target = str(script).replace("\\", "/")
    shell.write_text(
        f'#!/bin/bash\nexec python "{script_target}" "$@"\n',
        encoding="utf-8", newline="\n")
    batch.write_text(f'@python "{script}" %*\n', encoding="utf-8", newline="\r\n")
    shell.chmod(shell.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    path_entries = [Path(entry).resolve() for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry]
    if directory not in path_entries:
        print(f"Note: {directory} is not on PATH, so qr-gen will not be found yet.")
    print("Installed qr-gen and qr-gen.cmd.")
    return 0


def generate(args, parser):
    try:
        import qrcode
        from qrcode import util
        from qrcode.constants import (
            ERROR_CORRECT_L, ERROR_CORRECT_M, ERROR_CORRECT_Q, ERROR_CORRECT_H)
        from qrcode.exceptions import DataOverflowError
        from PIL import Image
    except ImportError:
        parser.exit(2,
            "qr-gen: missing qrcode or Pillow; run `python -m pip install \"qrcode[pil]\"`\n")

    levels = {
        "L": ERROR_CORRECT_L,
        "M": ERROR_CORRECT_M,
        "Q": ERROR_CORRECT_Q,
        "H": ERROR_CORRECT_H,
    }

    def attempt(version, ec):
        qr = qrcode.QRCode(
            version=version, error_correction=levels[ec],
            box_size=args.scale, border=args.border)
        qr.add_data(args.data, optimize=0)
        try:
            qr.make(fit=False)
        except DataOverflowError:
            return None
        return qr

    qr = None
    selected_ec = None
    versions = (args.version,) if args.version else range(1, 41)
    for version in versions:
        error_levels = (args.ec,) if args.ec else EC_STRENGTH
        for ec in error_levels:
            qr = attempt(version, ec)
            if qr is not None:
                selected_ec = ec
                break
        if qr is not None:
            break

    if qr is None:
        if args.version and args.ec:
            parser.error(f"data does not fit QR version {args.version} with EC {args.ec}")
        if args.version:
            parser.error(f"data does not fit QR version {args.version}")
        parser.error("data is too long for a QR code")

    mode_names = {
        util.MODE_NUMBER: "numeric",
        util.MODE_ALPHA_NUM: "alphanumeric",
        util.MODE_8BIT_BYTE: "byte",
        util.MODE_KANJI: "kanji",
    }
    encoding = ", ".join(sorted({mode_names.get(item.mode, str(item.mode))
        for item in qr.data_list}))
    total_modules = qr.modules_count + 2 * args.border
    total_pixels = total_modules * args.scale
    module_size = args.size / total_modules
    dpi = total_pixels * 25.4 / args.size
    foreground = "white" if args.invert else "black"
    background = "black" if args.invert else "white"

    if os.path.isfile(args.output):
        shutil.copyfile(args.output, args.output + ".BAK")
    qr.make_image(fill_color=foreground, back_color=background).save(
        args.output, dpi=(dpi, dpi))
    with Image.open(args.output) as image:
        stored_dpi = image.info.get("dpi", (dpi, dpi))[0]
        assert image.size == (total_pixels, total_pixels)

    print(f"QR version: {qr.version}")
    print(f"Error correction: {selected_ec}")
    print(f"Encoding: {encoding}")
    print(f"Active modules: {qr.modules_count} x {qr.modules_count}")
    print(f"Quiet zone: {args.border} modules per side")
    print(f"PNG dimensions: {total_pixels} x {total_pixels} pixels")
    print(f"Module size: {module_size:.6f} mm")
    print(f"PNG DPI: {stored_dpi:.6f}")
    print(f"Output: {args.output}")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "install":
        return install(argv[1:])
    parser = argument_parser()
    args = parser.parse_args(argv)
    try:
        return generate(args, parser)
    except OSError as error:
        parser.exit(2, f"qr-gen: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
