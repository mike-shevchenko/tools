#!/usr/bin/env python3
"""idle-compilers - make Windows run compilers and linkers at idle priority, whoever starts them.

Windows starts every process from an executable of a given file name in the priority class that
Image File Execution Options records for that name, as the CpuPriorityClass value of its
PerfOptions key. The script records Idle there for the compilers, assemblers and linkers of MSVC,
of LLVM with clang-cl and lld-link, of GCC with its cross toolchains for ARM, RISC-V, Xtensa, AVR
and other targets, and of other embedded and 8-bit toolchains. A build then yields the CPU to
everything else, whatever starts it, and so does whatever these programs start, since a process
inherits the Idle class from its parent.

A name counts in any directory, so every program of such a name runs at Idle priority; one that
is already running keeps the priority it has. The exception is a program that an MSYS2 or Cygwin
process starts directly, such as a shell or their make: their runtime names the priority class
of every program it starts, its own, which takes precedence over the registry, so there it takes
"nice -n 19" to get Idle, which is then passed on. Whatever a native program starts gets Idle
again, as the cc1 and ld of a native GCC driver do.

Usage: idle-compilers.py [on | off]

Without an argument, the script reports which of the names have Idle priority. "on" sets it for
all of them, and "off" removes it again, leaving any other priority class set for a name alone.
Both need administrator rights: without them, the script runs itself again as administrator in a
hidden window and prints what that run reported.
"""

# Written with the help of Claude Opus 5.5.

# TODO: Make the Idle priority hold for builds started from zsh and other MSYS2 processes, whose
# runtime starts every program in its own priority class, overriding the registry.

import argparse
import ctypes
import os
import subprocess
import sys
import tempfile
import winreg
from ctypes import wintypes

IFEO = "SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Image File Execution Options"
# The 64-bit view, which Windows reads for 32-bit and 64-bit programs alike.
VIEW = winreg.KEY_WOW64_64KEY
IDLE = 1
CLASSES = {1: "Idle", 2: "Normal", 3: "High", 5: "Below normal", 6: "Above normal"}

# MSVC runs its compiler passes as DLLs inside cl.exe.
MSVC = ["cl", "link", "lib", "ml", "ml64", "armasm", "armasm64"]
LLVM = [
    "clang", "clang++", "clang-cl", "clang-cpp", "lld", "ld.lld", "lld-link", "ld64.lld",
    "wasm-ld",
]
# GCC's driver and the programs it runs, which cross toolchains install under the same names.
GCC = [
    "gcc", "g++", "c++", "cc", "cpp", "cc1", "cc1plus", "lto1", "lto-wrapper", "collect2", "as",
    "ld", "ld.bfd", "ld.gold",
]
# Cross toolchains also have the driver, assembler and linker under prefixed names, which
# makefiles run directly.
CROSS_PREFIXES = [
    "x86_64-w64-mingw32", "i686-w64-mingw32", "x86_64-pc-cygwin",
    "arm-none-eabi", "aarch64-none-elf", "arm-none-linux-gnueabihf", "aarch64-none-linux-gnu",
    "riscv32-unknown-elf", "riscv64-unknown-elf", "riscv-none-elf", "riscv32-esp-elf",
    "xtensa-esp-elf", "xtensa-esp32-elf", "xtensa-esp32s2-elf", "xtensa-esp32s3-elf",
    "xtensa-lx106-elf", "esp32ulp-elf", "avr", "msp430-elf",
]
CROSS_TOOLS = ["gcc", "g++", "c++", "cpp", "as", "ld", "ld.bfd"]
OTHERS = [
    # IAR, Arm Compiler and Microchip XC.
    "iccarm", "ilinkarm", "iccriscv", "ilinkriscv", "armclang", "armcc", "armlink",
    "xc8-cc", "xc16-gcc", "xc32-gcc", "xc32-g++",
    # SDCC, cc65 and z88dk, whose drivers start the rest of their toolchains.
    "sdcc", "sdcpp", "sdld", "sdldz80", "sdldgb", "sdldstm8", "cl65", "cc65", "ld65", "zcc",
]

SEE_MASK_NOCLOSEPROCESS = 0x40
SW_HIDE = 0
INFINITE = 0xFFFFFFFF


class Error(Exception):
    pass


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def names():
    """The executable file names, each once, in the order of the lists above."""
    cross = [f"{prefix}-{tool}" for prefix in CROSS_PREFIXES for tool in CROSS_TOOLS]
    every = MSVC + LLVM + GCC + cross + OTHERS
    return list(dict.fromkeys(name.lower() + ".exe" for name in every))


def key_path(name, *subkeys):
    return "\\".join((IFEO, name) + subkeys)


def priority_class(name):
    """The priority class recorded for an executable name, or None."""
    try:
        with winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, key_path(name, "PerfOptions"), 0,
                winreg.KEY_QUERY_VALUE | VIEW) as key:
            value, kind = winreg.QueryValueEx(key, "CpuPriorityClass")
    except FileNotFoundError:
        return None
    return value if kind == winreg.REG_DWORD else None


def set_idle(name):
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, key_path(name, "PerfOptions"), 0,
            winreg.KEY_SET_VALUE | VIEW) as key:
        winreg.SetValueEx(key, "CpuPriorityClass", 0, winreg.REG_DWORD, IDLE)


def delete_if_empty(path):
    with winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | VIEW) as key:
        subkeys, values, _ = winreg.QueryInfoKey(key)
    if subkeys == 0 and values == 0:
        winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, path, VIEW)


def remove_idle(name):
    """Removes the priority class, then the keys it leaves empty, which hold nothing else."""
    with winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, key_path(name, "PerfOptions"), 0,
            winreg.KEY_SET_VALUE | VIEW) as key:
        winreg.DeleteValue(key, "CpuPriorityClass")
    delete_if_empty(key_path(name, "PerfOptions"))
    delete_if_empty(key_path(name))


def report():
    all_names = names()
    by_class = {}
    for name in all_names:
        by_class.setdefault(priority_class(name), []).append(name)
    idle = by_class.pop(IDLE, [])
    unset = by_class.pop(None, [])
    print(f"{len(idle)} of {len(all_names)} compiler and linker names run at Idle priority.")
    for value, group in sorted(by_class.items()):
        print(f"{CLASSES.get(value, f'Class {value}')} instead: {' '.join(group)}")
    if idle and unset:
        print(f"Not set: {' '.join(unset)}")


def switch_on():
    all_names = names()
    replaced = {}
    count = 0
    for name in all_names:
        previous = priority_class(name)
        if previous == IDLE:
            continue
        set_idle(name)
        count += 1
        if previous is not None:
            replaced.setdefault(previous, []).append(name)
    print(f"Set Idle priority for {count} names; {len(all_names) - count} had it already.")
    for value, group in sorted(replaced.items()):
        print(f"Was {CLASSES.get(value, f'class {value}')}: {' '.join(group)}")


def switch_off():
    count = 0
    for name in names():
        if priority_class(name) == IDLE:
            remove_idle(name)
            count += 1
    print(f"Removed Idle priority from {count} names.")


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def run_elevated(arguments):
    """Runs this script again as administrator in a hidden window, prints what that run reported
    and returns its exit code."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(SHELLEXECUTEINFOW),)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    # Made here rather than by that run, which would leave the file owned by Administrators.
    handle, report_path = tempfile.mkstemp(prefix="idle-compilers-", suffix=".txt")
    os.close(handle)
    try:
        info = SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = SEE_MASK_NOCLOSEPROCESS
        info.lpVerb = "runas"
        info.lpFile = sys.executable
        info.lpParameters = subprocess.list2cmdline(
            [os.path.abspath(__file__), *arguments, "--report", report_path])
        info.nShow = SW_HIDE
        if not shell32.ShellExecuteExW(ctypes.byref(info)):
            raise Error("unable to run as administrator: "
                    + ctypes.FormatError(ctypes.get_last_error()))
        kernel32.WaitForSingleObject(info.hProcess, INFINITE)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        kernel32.CloseHandle(info.hProcess)
        with open(report_path, encoding="utf-8") as file:
            output = file.read()
    finally:
        os.remove(report_path)
    if not output:
        raise Error("the run as administrator reported nothing")
    sys.stdout.write(output)
    return code.value


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", choices=("on", "off"))
    # The file where the run as administrator puts its output, for run_elevated() to print.
    parser.add_argument("--report", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.report:
        sys.stdout = sys.stderr = open(args.report, "w", encoding="utf-8")
    try:
        if args.command is None:
            report()
        elif not is_admin():
            if args.report:
                raise Error("the run as administrator has no administrator rights")
            return run_elevated([args.command])
        elif args.command == "on":
            switch_on()
        else:
            switch_off()
    except (OSError, Error) as e:
        print(f"ERROR: {e}")
        return 1
    finally:
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
