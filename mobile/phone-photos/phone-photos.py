#!/usr/bin/env python3
"""phone-photos - copy, move or verify a phone's camera photos month by month, over adb.

Lists the months of the phone's camera folder with their sizes and asks for a command followed by
comma-separated months, e.g. "move 2025-01, 2025-02". A month is taken from a file's modification
time, in this computer's time zone, and its folder is <folder>/<YYYY-MM>/.

copy: each file is pulled under a temporary name, checked against the SHA-256 the phone computes
    for it, and renamed into place.
move: the same, and only then is the file deleted on the phone.
verify: compares the month's files on the phone with those in its folder by name, size and
    SHA-256, lists every file that differs on either side in "<folder>/<YYYY-MM> diff.txt", and
    prints only the counts and the path of that list.

Month folders that exist already are merged into, and nothing in them is overwritten: a file of
the same name and the same content counts as copied; a file of the same name but other content
stays, and the phone's file is stored next to it as "<name> (1).jpg". So a month interrupted at any
point resumes on the next try, no file is ever lost, and after a move none stays on both sides.

Usage: phone-photos.py [folder]

The folder holds the month folders; the current directory by default. With several phones
connected, the script asks which one.
"""

# Written with the help of Claude Opus 5.5.

import argparse
import glob
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time

CAMERA_DIR = "/sdcard/DCIM/Camera"
GB = 1024 * 1024 * 1024
MB = 1024 * 1024
PROGRESS_INTERVAL_S = 5
SPINNER = "/-\\|"
SPINNER_INTERVAL_S = 0.5
HASH_BATCH = 100
MONTH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}$")
COMMANDS = ("copy", "move", "verify")
PROMPT = ("Months to process, comma-separated, starting with the command: copy, move, verify; "
        'e.g. "move 2035-01, 2035-02":')


class Error(Exception):
    pass


def find_adb():
    """Path of adb: $ADB, PATH, or where winget and the Android SDK put it on Windows."""
    candidates = [os.environ.get("ADB"), shutil.which("adb")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates += sorted(glob.glob(os.path.join(
            local, "Microsoft", "WinGet", "Packages", "Google.PlatformTools_*",
            "platform-tools", "adb.exe")))
        candidates.append(os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise Error("adb not found: install Android platform-tools or set ADB to its path.")


def native_path(path):
    """A path the native adb understands: MSYS2's and Cygwin's Python use /c/... paths."""
    if sys.platform in ("msys", "cygwin"):
        return subprocess.run(["cygpath", "-m", path], capture_output=True, text=True,
                check=True).stdout.strip()
    return path


class Phone:
    def __init__(self, adb, serial):
        self.adb = adb
        self.serial = serial
        # Keep MSYS2 from rewriting phone paths such as /sdcard/... into Windows paths.
        self.env = dict(os.environ, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")

    def run(self, *args, check=True):
        result = subprocess.run([self.adb, "-s", self.serial, *args], env=self.env,
                stdin=subprocess.DEVNULL, capture_output=True)
        out = result.stdout.decode("utf-8", "replace").replace("\r", "")
        if check and result.returncode != 0:
            err = result.stderr.decode("utf-8", "replace").strip()
            raise Error(f"adb {' '.join(args)[:80]} failed: {err or out.strip()}")
        return result.returncode, out

    def shell(self, command, check=True):
        return self.run("shell", command, check=check)[1]

    def free_bytes(self):
        """Free space of the phone's shared storage, or None if df gives nothing usable."""
        fields = self.shell("df -k /storage/emulated | tail -1", check=False).split()
        if len(fields) >= 4 and fields[3].isdigit():
            return int(fields[3]) * 1024
        return None

    def describe(self):
        model = self.shell("getprop ro.product.model", check=False).strip()
        name = self.shell("settings get global device_name", check=False).strip()
        return f"{name} ({model}, serial {self.serial})" if name else f"{model} ({self.serial})"


def adb_devices(adb):
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    out = subprocess.run([adb, "devices"], env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True).stdout
    devices = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            devices[parts[0]] = parts[1]
    return devices


def connect(adb):
    """Step 1: wait for a phone with USB debugging allowed, and pick it."""
    said = None
    while True:
        devices = adb_devices(adb)
        ready = [s for s, st in devices.items() if st == "device"]
        if len(ready) == 1:
            return Phone(adb, ready[0])
        if len(ready) > 1:
            print("Several phones are connected:")
            for i, serial in enumerate(ready, 1):
                print(f"  {i}. {Phone(adb, serial).describe()}")
            choice = input("Which one (number): ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(ready):
                return Phone(adb, ready[int(choice) - 1])
            continue
        if "unauthorized" in devices.values():
            message = "The phone asks to allow USB debugging: accept the prompt on its screen."
        else:
            message = "Waiting for a phone: connect it by USB, with USB debugging on."
        if message != said:
            print(message)
            said = message
        time.sleep(2)


def list_files(phone, src):
    """Files of the camera folder as {name: (size, mtime)}, hidden ones skipped."""
    # A file deleted between find and stat - by the camera app, say - is just left out.
    out = phone.shell(f"cd '{src}' && find . -maxdepth 1 -type f ! -name '.*' -print0 "
            "| xargs -0 stat -c '%Y|%s|%n' 2>/dev/null; true")
    files = {}
    for line in out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3 and parts[2].startswith("./"):
            files[parts[2][2:]] = (int(parts[1]), int(parts[0]))
    return files


def list_folder(dest):
    """Files of a month folder as {name: size}; hidden ones are skipped, as on the phone."""
    files = {}
    if not os.path.isdir(dest):
        return files
    for entry in os.scandir(dest):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        info = entry.stat()
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
            continue
        files[entry.name] = info.st_size
    return files


def month_of(mtime):
    return time.strftime("%Y-%m", time.localtime(mtime))


def size_text(size):
    return f"{size / GB:.2f} GB"


def bytes_text(size):
    return f"{size:,} bytes".replace(",", "'")


def show_months(files):
    """Step 2: one line per month, oldest first."""
    months = {}
    for size, mtime in files.values():
        month = month_of(mtime)
        months[month] = months.get(month, 0) + size
    if not months:
        print("No files in the camera folder.")
    for month in sorted(months):
        print(f"{month} {months[month] / GB:.1f} GB")
    return months


def local_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(MB), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_on_phone(phone, src, names):
    bad = [name for name in names if "'" in name or "/" in name or "\n" in name]
    if bad:
        raise Error(f"Unexpected characters in file names, e.g. {bad[0]!r}.")
    hashes = {}
    try:
        for start in range(0, len(names), HASH_BATCH):
            batch = names[start:start + HASH_BATCH]
            print(f"\rComputing checksums on the phone: {start}/{len(names)} files", end="",
                    flush=True)
            quoted = " ".join(f"'{name}'" for name in batch)
            for line in phone.shell(f"cd '{src}' && sha256sum {quoted}").splitlines():
                digest, _, name = line.partition("  ")
                if name:
                    hashes[name] = digest
    except BaseException:
        print()
        raise
    print(f"\rComputing checksums on the phone: {len(names)}/{len(names)} files")
    missing = [name for name in names if name not in hashes]
    if missing:
        raise Error(f"The phone gave no hash for {len(missing)} files, e.g. {missing[0]}.")
    return hashes


def hash_in_folder(dest, names):
    hashes = {}
    try:
        for i, name in enumerate(names):
            print(f"\rComputing checksums in the folder: {i}/{len(names)} files", end="",
                    flush=True)
            hashes[name] = local_sha256(os.path.join(dest, name))
    except BaseException:
        print()
        raise
    print(f"\rComputing checksums in the folder: {len(names)}/{len(names)} files")
    return hashes


def place_for(dest, name, digest):
    """Where the file goes: (path, True) if a copy with this content is there already, else
    (path, False) with the first free name of "<name>", "<name> (1)", "<name> (2)", ..."""
    stem, ext = os.path.splitext(name)
    for n in range(10000):
        path = os.path.join(dest, name if n == 0 else f"{stem} ({n}){ext}")
        if not os.path.exists(path):
            return path, False
        if local_sha256(path) == digest:
            return path, True
    raise Error(f"Too many files named like {name} in {dest}.")


def delete_on_phone(phone, src, name):
    path = f"{src}/{name}"
    code, _ = phone.run("shell", f"rm -- '{path}' && [ ! -e '{path}' ]", check=False)
    if code != 0:
        raise Error(f"Unable to delete {path} on the phone.")


class Progress:
    """The progress line: on a terminal, rewritten in place behind a turning spinner; otherwise
    printed anew every PROGRESS_INTERVAL_S."""

    def __init__(self, phone, total_files, total_bytes):
        self.phone = phone
        self.files_left = total_files
        self.bytes_left = total_bytes
        self.start = time.monotonic()
        self.moved_bytes = 0
        self.last = 0.0
        self.tty = sys.stdout.isatty()
        self.text = ""
        self.turn = 0
        self.width = 0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.spinner = None
        self.update(self.start)
        if self.tty:
            self.spinner = threading.Thread(target=self.spin, daemon=True)
            self.spinner.start()

    def done(self, size):
        self.files_left -= 1
        self.bytes_left -= size
        self.moved_bytes += size
        now = time.monotonic()
        if now - self.last >= PROGRESS_INTERVAL_S:
            self.update(now)

    def update(self, now):
        self.last = now
        rate = self.moved_bytes / max(now - self.start, 0.001)
        if rate > 0:
            timing = f"about {self.bytes_left / rate / 60:.0f} min; {rate / MB:.1f} MB/s"
        else:
            timing = "time unknown"
        free = self.phone.free_bytes()
        free_text = size_text(free) if free is not None else "unknown"
        text = (f"{self.files_left} files, {size_text(self.bytes_left)} to go, {timing}; "
                f"phone free {free_text}")
        with self.lock:
            self.text = text
            if self.tty:
                self.draw()
            else:
                print(text, flush=True)

    def draw(self):
        # The caller holds the lock: the spinner thread draws the line too.
        line = f"{SPINNER[self.turn % len(SPINNER)]} {self.text}"
        print("\r" + line.ljust(self.width), end="", flush=True)
        self.width = len(line)

    def spin(self):
        while not self.stop.wait(SPINNER_INTERVAL_S):
            with self.lock:
                self.turn += 1
                self.draw()

    def finish(self):
        """Ends the line; further calls do nothing."""
        if self.spinner:
            self.stop.set()
            self.spinner.join()
            self.spinner = None
            print()


def transfer_month(phone, src, dest_root, month, files, delete):
    """Copies the files of one month into its folder, deleting each on the phone if `delete`."""
    names = sorted(name for name, (_, mtime) in files.items() if month_of(mtime) == month)
    if not names:
        print(f"{month}: No files on the phone.")
        return
    total = sum(files[name][0] for name in names)
    dest = os.path.join(dest_root, month)
    os.makedirs(dest, exist_ok=True)
    free = shutil.disk_usage(dest).free
    if free < total:
        raise Error(f"{month} needs {size_text(total)}, but {dest} has {size_text(free)} free.")
    # A leftover temporary file is never the only copy: the phone's file goes only after rename.
    for leftover in glob.glob(os.path.join(dest, ".*.part")):
        os.remove(leftover)

    verb = "Moving" if delete else "Copying"
    print(f"{month}: {verb} {len(names)} files, {size_text(total)}, to {dest}")
    hashes = hash_on_phone(phone, src, names)
    progress = Progress(phone, len(names), total)
    started = time.monotonic()
    already = []
    renamed = []
    part = None
    try:
        for name in names:
            final, present = place_for(dest, name, hashes[name])
            if present:
                already.append(name)
            else:
                part = os.path.join(dest, f".{name}.part")
                phone.run("pull", "-a", f"{src}/{name}", native_path(part))
                if local_sha256(part) != hashes[name]:
                    raise Error(f"Checksum mismatch after pulling {name}.")
                if os.path.exists(final):
                    raise Error(f"{final} appeared during the copy.")
                os.rename(part, final)
                part = None
                if os.path.basename(final) != name:
                    renamed.append(os.path.basename(final))
            if delete:
                delete_on_phone(phone, src, name)
            progress.done(files[name][0])
    finally:
        progress.finish()
        if part and os.path.exists(part):
            os.remove(part)

    minutes = (time.monotonic() - started) / 60
    print()
    print(f"{'Moved' if delete else 'Copied'} {len(names)} files of {month}, "
            f"{size_text(total)}, to {dest} in {minutes:.0f} min.")
    if already:
        print(f"{len(already)} of them were in the folder already, with the same content.")
    if renamed:
        print(f"{len(renamed)} met a different file of the same name and are stored as "
                f"\"<name> (N)\", e.g. {renamed[0]}.")
    if not delete:
        return
    left = [name for name, (_, mtime) in list_files(phone, src).items()
            if month_of(mtime) == month or name in hashes]
    if left:
        print(f"WARNING: {len(left)} files of {month} are still on the phone, e.g. {left[0]}.")
    else:
        print(f"No file of {month} is left on the phone.")


def verify_month(phone, src, dest_root, month, files):
    """Compares the month's files on the phone and in its folder by name, size and SHA-256, and
    lists the differences in "<month> diff.txt" next to the month's folder."""
    dest = os.path.join(dest_root, month)
    on_phone = {name: size for name, (size, mtime) in files.items() if month_of(mtime) == month}
    in_folder = list_folder(dest)
    print(f"{month}: Verifying against {dest}")
    # Only a file of the same name and size on both sides needs its checksums compared.
    same_size = sorted(name for name, size in on_phone.items() if in_folder.get(name) == size)
    phone_hashes = hash_on_phone(phone, src, same_size) if same_size else {}
    folder_hashes = hash_in_folder(dest, same_size) if same_size else {}

    lines = []
    phone_bad = 0
    folder_bad = 0
    for name in sorted(set(on_phone) | set(in_folder)):
        if name not in in_folder:
            lines.append(f"Only on the phone: {name}, {bytes_text(on_phone[name])}")
            phone_bad += 1
            continue
        if name not in on_phone:
            lines.append(f"Only in the folder: {name}, {bytes_text(in_folder[name])}")
            folder_bad += 1
            continue
        if on_phone[name] != in_folder[name]:
            lines.append(f"Size differs: {name}, {bytes_text(on_phone[name])} on the phone, "
                    f"{bytes_text(in_folder[name])} in the folder")
        elif phone_hashes[name] != folder_hashes[name]:
            lines.append(f"Content differs: {name}, {bytes_text(on_phone[name])} on both sides")
        else:
            continue
        phone_bad += 1
        folder_bad += 1

    report = os.path.join(dest_root, f"{month} diff.txt")
    if not lines:
        # A list left by an earlier verify would no longer be true.
        if os.path.exists(report):
            os.remove(report)
        print(f"{month}: All {len(on_phone)} files match.")
        return
    with open(report, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{month}: {len(on_phone)} files in {src} on the phone, {len(in_folder)} in "
                f"{dest}\n")
        f.write(f"Mismatching: {phone_bad} files on the phone, {folder_bad} in the folder\n\n")
        f.write("\n".join(lines) + "\n")
    print(f"{month}: {phone_bad} mismatching files on the phone, {folder_bad} in the folder, "
            f"listed in {report}")


def main():
    parser = argparse.ArgumentParser(
            description="Copy, move or verify a phone's camera photos month by month.")
    parser.add_argument("folder", nargs="?", default=".",
            help="folder holding the month folders (default: current directory)")
    args = parser.parse_args()
    dest_root = os.path.abspath(args.folder)
    if not os.path.isdir(dest_root):
        print(f"ERROR: {dest_root} is not a folder.")
        return 1
    src = CAMERA_DIR

    try:
        phone = connect(find_adb())
        print(f"Phone: {phone.describe()}")
        print(f"Month folders go to {dest_root}")
        while True:
            print()
            files = list_files(phone, src)
            months = show_months(files)
            print(PROMPT)
            answer = input().split(None, 1)
            if not answer:
                return 0
            command = answer[0].lower()
            rest = answer[1] if len(answer) > 1 else ""
            chosen = list(dict.fromkeys(m.strip() for m in rest.split(",") if m.strip()))
            if command not in COMMANDS or not chosen:
                print('Start with copy, move or verify, then the months, e.g. "copy 2035-01"')
                continue
            unknown = [m for m in chosen if not MONTH_RE.match(m) or m not in months]
            if unknown:
                print(f"Not among the months listed: {', '.join(unknown)}")
                continue
            for i, month in enumerate(chosen):
                if i:
                    print()
                try:
                    if command == "verify":
                        verify_month(phone, src, dest_root, month, files)
                    else:
                        transfer_month(phone, src, dest_root, month, files, command == "move")
                except (Error, KeyboardInterrupt) as e:
                    if isinstance(e, Error):
                        print(f"ERROR: {e}")
                    else:
                        print("Interrupted.")
                    if command != "verify":
                        print("Nothing is lost: choose the month again to resume it.")
                    break
    except (KeyboardInterrupt, EOFError):
        print()
        return 1
    except Error as e:
        print(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
