#!/usr/bin/env python3
"""Convert Claude Code session logs to HTML, using session titles as filenames."""

# Written with the help of Kimi.

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


WORKER_DOWNLOAD_URL = (
    "https://raw.githubusercontent.com/ivh/claudecode_to_html/"
    "master/claudecode_to_html.py"
)
INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
PATH_COLOR = "\033[96m"
ID_COLOR = "\033[37m"
TITLE_COLOR = "\033[93m"
END_COLOR = "\033[0m"


def colors_wanted():
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 4)
    return True


USE_COLOR = colors_wanted()


def colored(text, color):
    return f"{color}{text}{END_COLOR}" if USE_COLOR else text


def session_label(jsonl_path, title):
    if title:
        return colored(title, TITLE_COLOR)
    return colored(jsonl_path.stem, ID_COLOR)


def read_session_title(jsonl_path):
    title = None
    prompt = ""
    try:
        with open(jsonl_path, encoding="utf-8", errors="replace") as transcript:
            for line in transcript:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("type") == "custom-title":
                    title = record.get("customTitle", "")
                    continue
                if prompt or record.get("type") != "user":
                    continue
                message = record.get("message")
                if not isinstance(message, dict):
                    continue
                content = message.get("content")
                if isinstance(content, list):
                    content = " ".join(
                        part.get("text", "")
                        for part in content
                        if isinstance(part, dict)
                    )
                if isinstance(content, str) and content.strip():
                    prompt = " ".join(content.split())[:70]
    except OSError:
        pass
    return title if title is not None else f'"{prompt}"'


def get_session_titles(projects_dir):
    print("Reading session titles from Claude Code transcripts...", flush=True)
    titles = {}
    for jsonl_path in projects_dir.glob("*/*.jsonl"):
        title = read_session_title(jsonl_path)
        if title and title != '""':
            titles[jsonl_path.stem.lower()] = title
    print(f"Found {len(titles)} named sessions.", flush=True)
    return titles


def safe_filename(name, fallback):
    filename = INVALID_FILENAME_CHARS_RE.sub("_", name).strip(" .")
    if not filename:
        filename = fallback
    if filename.upper() in WINDOWS_RESERVED_NAMES:
        filename = f"_{filename}"
    return filename[:150].rstrip(" .") or fallback


def output_path_for(jsonl_path, titles, output_dir, used_paths):
    session_id = jsonl_path.stem
    base_name = safe_filename(titles.get(session_id.lower(), session_id), session_id)
    output_path = output_dir / f"{base_name}.html"
    if output_path.as_posix().lower() in used_paths:
        output_path = output_dir / f"{base_name}-{session_id}.html"
    used_paths.add(output_path.as_posix().lower())
    return output_path


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.cwd(),
        help="directory for HTML files (default: current directory)",
    )
    parser.add_argument(
        "--session",
        help="convert only the session with this exact UUID or title",
    )
    return parser.parse_args()


def resolve_worker():
    launcher = shutil.which("claudecode-to-html")
    if launcher:
        return [launcher]

    script = shutil.which("claudecode_to_html.py", mode=os.F_OK)
    if script:
        return [sys.executable, script]

    script_path = Path.cwd() / "claudecode_to_html.py"
    if script_path.is_file():
        return [sys.executable, str(script_path)]
    return None


def convert_session(worker, jsonl_path, output_path, title, index, total):
    label = session_label(jsonl_path, title)
    session_id = colored(jsonl_path.stem, ID_COLOR)
    source_dir = colored(str(jsonl_path.parent) + os.sep, PATH_COLOR)
    print(
        f"[{index}/{total}] Loading session {label} ({session_id}) from {source_dir}",
        flush=True,
    )
    return subprocess.run(
        [
            *worker,
            str(jsonl_path),
            str(output_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
    )


def indented(output):
    return "\n".join(f"  {line}" for line in output.strip().splitlines())


def main():
    args = parse_args()
    worker = resolve_worker()
    if worker is None:
        print(
            "Error: Could not find 'claudecode-to-html' or 'claudecode_to_html.py'.",
            file=sys.stderr,
        )
        print(f"Download the worker script from:\n  {WORKER_DOWNLOAD_URL}", file=sys.stderr)
        print(
            "Put 'claudecode-to-html' on PATH, or 'claudecode_to_html.py' "
            "on PATH or in the current directory.",
            file=sys.stderr,
        )
        return 1

    projects_dir = Path.home() / ".claude" / "projects"
    output_dir = args.output_dir.resolve()

    if not projects_dir.is_dir():
        print(f"Error: Session directory not found: {projects_dir}", file=sys.stderr)
        return 1

    titles = get_session_titles(projects_dir)
    jsonl_paths = sorted(projects_dir.rglob("*.jsonl"))
    if args.session:
        jsonl_paths = [
            path for path in jsonl_paths
            if args.session in (path.stem, titles.get(path.stem.lower()))
        ]
        if not jsonl_paths:
            print(f"Error: No session has the UUID or title '{args.session}'.", file=sys.stderr)
            return 1

    print(f"Found {len(jsonl_paths)} JSONL file(s) to convert.", flush=True)
    print(f"Output directory: {colored(str(output_dir) + os.sep, PATH_COLOR)}", flush=True)
    if not jsonl_paths:
        return 0
    output_dir.mkdir(parents=True, exist_ok=True)

    used_paths = set()
    jobs = []
    for index, jsonl_path in enumerate(jsonl_paths, start=1):
        title = titles.get(jsonl_path.stem.lower())
        output_path = output_path_for(jsonl_path, titles, output_dir, used_paths)
        jobs.append(
            (worker, jsonl_path, output_path, title, index, len(jsonl_paths))
        )

    cpu_count = os.cpu_count() or 1
    worker_count = min(cpu_count, len(jobs))
    print(
        f"Running with up to {worker_count} parallel conversion(s) "
        f"across {cpu_count} detected logical CPUs.",
        flush=True,
    )

    failures = []
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_to_job = {
            executor.submit(convert_session, *job): job[1:4]
            for job in jobs
        }
        for completed, future in enumerate(as_completed(future_to_job), start=1):
            jsonl_path, output_path, title = future_to_job[future]
            label = session_label(jsonl_path, title)
            try:
                result = future.result()
            except Exception as error:
                failures.append(jsonl_path)
                print(f"Failed: {jsonl_path}: {error}", file=sys.stderr, flush=True)
                continue

            output_name = colored(output_path.name, PATH_COLOR)
            if result.returncode == 0:
                message = f"[{completed}/{len(jobs)}] Finished {label} -> {output_name}"
                message += "\n  Messages loaded."
                stream = sys.stdout
            else:
                failures.append(jsonl_path)
                message = (
                    f"[{completed}/{len(jobs)}] Failed {label} "
                    f"with exit code {result.returncode}"
                )
                stream = sys.stderr
            if result.stdout.strip():
                message += "\n" + indented(result.stdout)
            if result.stderr.strip():
                message += "\n" + indented(result.stderr)
            print(message, file=stream, flush=True)

    converted_count = len(jsonl_paths) - len(failures)
    print(f"\nConverted {converted_count}/{len(jsonl_paths)} session(s).", flush=True)
    if failures:
        print("Failed sessions:", file=sys.stderr)
        for path in failures:
            print(f"  {path}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
