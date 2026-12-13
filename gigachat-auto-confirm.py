#!/usr/bin/env python3
"""Approve GigaCode permission menus in a Windows console.

The session is selected by its console title. Matching is case-insensitive, with an exact match
preferred over substring matches. The script detects only a selected item 1 followed by item 2 and
chooses item 1 by default. Use --allow-for-project for item 2 or --allow-for-user for item 3. It
writes the required Down keys and Enter to that console's input queue without interpreting the
requested tool call or changing the foreground window. The session JSONL path is printed once at
startup. After each approval, the script prints the local time and the number of its last line
captured before the keys were sent.

Examples:
    gigachat-auto-confirm --list
    gigachat-auto-confirm "GigaCode - my-project"
    gigachat-auto-confirm my-project
    gigachat-auto-confirm my-project --allow-for-project
    gigachat-auto-confirm my-project --dry-run
    python gigachat-auto-confirm.py install C:/Programs
"""
# Written with the help of Kimi.

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

TOOL_NAME = "gigachat-auto-confirm"
SELECTED_FIRST = re.compile(r"^\s*\u203a\s*1\.\s+\S")
SECOND_ITEM = re.compile(r"^\s*2\.\s+\S")
THIRD_ITEM = re.compile(r"^\s*3\.\s+\S", re.MULTILINE)
KEY_EVENT = 0x0001
VK_DOWN = 0x28
VK_RETURN = 0x0D


class Error(Exception):
    pass


@dataclass(frozen=True)
class ConsoleSession:
    title: str
    pids: tuple


class Coord(ctypes.Structure):
    _fields_ = [("x", wintypes.SHORT), ("y", wintypes.SHORT)]


class SmallRect(ctypes.Structure):
    _fields_ = [("left", wintypes.SHORT), ("top", wintypes.SHORT),
        ("right", wintypes.SHORT), ("bottom", wintypes.SHORT)]


class ConsoleInfo(ctypes.Structure):
    _fields_ = [("size", Coord), ("cursor", Coord), ("attributes", wintypes.WORD),
        ("window", SmallRect), ("maximum_window", Coord)]


class KeyEventRecord(ctypes.Structure):
    _fields_ = [("key_down", wintypes.BOOL), ("repeat_count", wintypes.WORD),
        ("virtual_key", wintypes.WORD), ("scan_code", wintypes.WORD),
        ("unicode_char", wintypes.WCHAR), ("control_state", wintypes.DWORD)]


class InputEvent(ctypes.Union):
    _fields_ = [("key", KeyEventRecord), ("padding", ctypes.c_byte * 20)]


class InputRecord(ctypes.Structure):
    _fields_ = [("event_type", wintypes.WORD), ("event", InputEvent)]


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD), ("default_heap", ctypes.c_size_t),
        ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent_pid", wintypes.DWORD), ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD), ("executable", wintypes.WCHAR * 260)]


def kernel32():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE
    dword = wintypes.DWORD
    bool_result = wintypes.BOOL
    api.FreeConsole.argtypes = []
    api.FreeConsole.restype = bool_result
    api.GetCurrentProcessId.argtypes = []
    api.GetCurrentProcessId.restype = dword
    api.AttachConsole.argtypes = [dword]
    api.AttachConsole.restype = bool_result
    api.GetConsoleTitleW.argtypes = [wintypes.LPWSTR, dword]
    api.GetConsoleTitleW.restype = dword
    api.GetConsoleProcessList.argtypes = [ctypes.POINTER(dword), dword]
    api.GetConsoleProcessList.restype = dword
    api.CreateFileW.argtypes = [wintypes.LPCWSTR, dword, dword, wintypes.LPVOID,
        dword, dword, handle]
    api.CreateFileW.restype = handle
    api.GetConsoleScreenBufferInfo.argtypes = [handle, ctypes.POINTER(ConsoleInfo)]
    api.GetConsoleScreenBufferInfo.restype = bool_result
    api.ReadConsoleOutputCharacterW.argtypes = [handle, wintypes.LPWSTR, dword, Coord,
        ctypes.POINTER(dword)]
    api.ReadConsoleOutputCharacterW.restype = bool_result
    api.WriteConsoleInputW.argtypes = [handle, ctypes.POINTER(InputRecord), dword,
        ctypes.POINTER(dword)]
    api.WriteConsoleInputW.restype = bool_result
    api.CloseHandle.argtypes = [handle]
    api.CloseHandle.restype = bool_result
    api.CreateToolhelp32Snapshot.argtypes = [dword, dword]
    api.CreateToolhelp32Snapshot.restype = handle
    api.Process32FirstW.argtypes = [handle, ctypes.POINTER(ProcessEntry)]
    api.Process32FirstW.restype = bool_result
    api.Process32NextW.argtypes = [handle, ctypes.POINTER(ProcessEntry)]
    api.Process32NextW.restype = bool_result
    return api


def check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def attached_process_ids(api):
    count = 64
    processes = (wintypes.DWORD * count)()
    actual = api.GetConsoleProcessList(processes, count)
    if actual > count:
        processes = (wintypes.DWORD * actual)()
        actual = api.GetConsoleProcessList(processes, actual)
    return tuple(processes[:actual])


class ConsoleAttachment:
    def __init__(self, api, pid):
        self.api = api
        self.pid = pid
        self.return_pids = attached_process_ids(api)
        self.api.FreeConsole()
        try:
            check(self.api.AttachConsole(pid))
        except OSError:
            self.restore()
            raise

    def restore(self):
        self.api.FreeConsole()
        current = self.api.GetCurrentProcessId()
        for pid in self.return_pids:
            if pid != current and self.api.AttachConsole(pid):
                break

    def close(self):
        self.restore()

    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        self.close()

    def title(self):
        buffer = ctypes.create_unicode_buffer(1024)
        length = self.api.GetConsoleTitleW(buffer, len(buffer))
        return " ".join(buffer.value[:length].split())

    def process_ids(self):
        current = self.api.GetCurrentProcessId()
        pids = tuple(pid for pid in attached_process_ids(self.api) if pid != current)
        return pids or (self.pid,)

    def open_file(self, name):
        handle = self.api.CreateFileW(name, 0x80000000 | 0x40000000, 3, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def read_visible_text(self):
        handle = self.open_file("CONOUT$")
        try:
            info = ConsoleInfo()
            check(self.api.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)))
            rows = info.window.bottom - info.window.top + 1
            size = info.size.x * rows
            buffer = ctypes.create_unicode_buffer(size)
            count = wintypes.DWORD()
            check(self.api.ReadConsoleOutputCharacterW(handle, buffer, size,
                Coord(0, info.window.top), ctypes.byref(count)))
            raw = ctypes.string_at(ctypes.addressof(buffer), count.value * 2)
            text = raw.decode("utf-16-le")
            lines = [text[y * info.size.x:(y + 1) * info.size.x].rstrip()
                for y in range(rows)]
            return "\n".join(lines).rstrip()
        finally:
            self.api.CloseHandle(handle)

    def press(self, virtual_keys):
        handle = self.open_file("CONIN$")
        try:
            records = (InputRecord * (2 * len(virtual_keys)))()
            for index, (virtual_key, key_down) in enumerate(
                    (item for key in virtual_keys for item in ((key, True), (key, False)))):
                records[index].event_type = KEY_EVENT
                records[index].event.key.key_down = key_down
                records[index].event.key.repeat_count = 1
                records[index].event.key.virtual_key = virtual_key
            written = wintypes.DWORD()
            check(self.api.WriteConsoleInputW(handle, records, len(records),
                ctypes.byref(written)))
            if written.value != len(records):
                raise Error(f"console accepted only {written.value} of {len(records)} key events")
        finally:
            self.api.CloseHandle(handle)

    def approve(self, option=1):
        for _ in range(option - 1):
            self.press((VK_DOWN,))
            time.sleep(0.5)
        self.press((VK_RETURN,))


def process_ids(api):
    snapshot = api.CreateToolhelp32Snapshot(2, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        result = api.Process32FirstW(snapshot, ctypes.byref(entry))
        while result:
            yield entry.pid
            result = api.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        api.CloseHandle(snapshot)


def console_sessions(api):
    sessions = []
    seen = set()
    for pid in process_ids(api):
        if pid in seen or pid == api.GetCurrentProcessId():
            continue
        try:
            with ConsoleAttachment(api, pid) as console:
                title = console.title()
                pids = console.process_ids()
        except OSError:
            continue
        seen.update(pids)
        if title:
            sessions.append(ConsoleSession(title, pids))
    return sorted(sessions, key=lambda session: (session.title.casefold(), session.pids))


def select_session(sessions, name):
    normalized = " ".join(name.split()).casefold()
    if not normalized:
        raise Error("session name must not be empty")
    exact = [session for session in sessions if session.title.casefold() == normalized]
    matches = exact or [session for session in sessions if normalized in session.title.casefold()]
    if not matches:
        raise Error(f"no console session matches {name!r}; use --list to see available titles")
    if len(matches) > 1:
        titles = ", ".join(repr(session.title) for session in matches)
        raise Error(f"session name {name!r} is ambiguous: {titles}")
    return matches[0]


def permission_prompt(text):
    lines = text.splitlines()
    for index in range(len(lines) - 1):
        if SELECTED_FIRST.match(lines[index]) and SECOND_ITEM.match(lines[index + 1]):
            return "\n".join(lines[index:])
    return None


def approval_option(args):
    if args.allow_for_user:
        return 3
    if args.allow_for_project:
        return 2
    return 1


def option_available(prompt, option):
    return option != 3 or THIRD_ITEM.search(prompt) is not None


class PromptLatch:
    def __init__(self):
        self.approved = None

    def check(self, text):
        prompt = permission_prompt(text)
        if prompt is None:
            self.approved = None
            return None
        if prompt == self.approved:
            return None
        self.approved = prompt
        return prompt


def with_session(session, operation):
    api = kernel32()
    last_error = None
    for pid in session.pids:
        try:
            with ConsoleAttachment(api, pid) as console:
                return operation(console)
        except OSError as error:
            last_error = error
    raise Error(f"console session {session.title!r} is no longer accessible: {last_error}")


def session_log_path(session, home=None):
    home = Path(home) if home is not None else Path.home()
    projects = home / ".gigacode" / "projects"
    matches = []
    for runtime_path in projects.glob("*/chats/*.runtime.json"):
        try:
            runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if runtime.get("pid") in session.pids:
            matches.append((runtime, runtime_path))
    if not matches:
        raise Error(f"no GigaCode runtime file matches PIDs {session.pids}")
    runtime, runtime_path = max(matches, key=lambda item: item[0].get("started_at", 0))
    log_path = runtime_path.with_name(f"{runtime['session_id']}.jsonl")
    if not log_path.is_file():
        raise Error(f"session log does not exist: {log_path}")
    return log_path


def jsonl_line_count(path):
    count = 0
    last = b""
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            count += chunk.count(b"\n")
            last = chunk[-1:]
    return count + bool(last and last != b"\n")


def monitor(args):
    api = kernel32()
    session = select_session(console_sessions(api), args.session)
    log_path = None if args.dry_run else session_log_path(session)
    print(f"Watching {session.title!r} (PIDs: {', '.join(map(str, session.pids))})", flush=True)
    if log_path is not None:
        print(f"Log: {log_path}", flush=True)
    option = approval_option(args)
    latch = PromptLatch()
    while True:
        text = with_session(session, lambda console: console.read_visible_text())
        prompt = latch.check(text)
        if prompt is not None:
            if not option_available(prompt, option):
                print("Option 3 is not available; no keys sent.", flush=True)
            elif args.dry_run:
                print(f"Permission prompt detected in {session.title!r}; dry run, no keys sent.",
                    flush=True)
            else:
                line_number = jsonl_line_count(log_path)
                with_session(session, lambda console: console.approve(option))
                timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                print(f"{timestamp} Log line {line_number}", flush=True)
        time.sleep(args.interval)


def positive_float(value):
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def argument_parser():
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", nargs="?",
        help="console title or a unique substring of it; see --list")
    parser.add_argument("--list", action="store_true", help="list console titles and their PIDs")
    choices = parser.add_mutually_exclusive_group()
    choices.add_argument("-p", "--allow-for-project", action="store_true",
        help="select option 2: allow similar commands for this project")
    choices.add_argument("-u", "--allow-for-user", action="store_true",
        help="select option 3: allow similar commands for this user")
    parser.add_argument("--dry-run", action="store_true",
        help="detect prompts without sending keys")
    parser.add_argument("--interval", type=positive_float, default=0.5, metavar="SECONDS",
        help="polling interval (default: %(default)s)")
    return parser


def install(argv):
    parser = argparse.ArgumentParser(
        prog=f"{TOOL_NAME} install",
        description=f"Install the {TOOL_NAME} and {TOOL_NAME}.cmd wrappers.")
    parser.add_argument("directory", help="directory on PATH in which to write the wrappers")
    parser.add_argument("-n", "--dry-run", action="store_true")
    args = parser.parse_args(argv)

    directory = Path(args.directory).resolve()
    if not directory.is_dir():
        parser.error(f"not a directory: {directory}")
    script = Path(__file__).resolve()
    shell = directory / TOOL_NAME
    batch = directory / f"{TOOL_NAME}.cmd"

    print(f"Wrappers: {shell} and {batch}")
    print(f"Script: {script}")
    if args.dry_run:
        print("Dry run, nothing written.")
        return 0

    script_target = str(script).replace("\\", "/")
    interpreter = str(Path(sys.executable).resolve())
    shell.write_text(
        f'#!/bin/bash\nexec "$(cygpath -u "{interpreter}")" "{script_target}" "$@"\n',
        encoding="utf-8", newline="\n")
    batch.write_text(f'@"{interpreter}" "{script}" %*\n', encoding="utf-8", newline="\r\n")
    shell.chmod(shell.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    path_entries = [Path(entry).resolve() for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry]
    if directory not in path_entries:
        print(f"Note: {directory} is not on PATH, so {TOOL_NAME} will not be found yet.")
    print(f"Installed {TOOL_NAME} and {TOOL_NAME}.cmd.")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "install":
        return install(argv[1:])
    parser = argument_parser()
    args = parser.parse_args(argv)
    try:
        if args.list:
            if args.session:
                parser.error("SESSION cannot be used with --list")
            for session in console_sessions(kernel32()):
                print(f"{session.title} [{', '.join(map(str, session.pids))}]")
            return 0
        if not args.session:
            parser.error("SESSION is required unless --list is used")
        return monitor(args)
    except (Error, OSError) as error:
        parser.exit(2, f"{TOOL_NAME}: {error}\n")
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
