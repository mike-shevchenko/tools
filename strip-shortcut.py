#!/usr/bin/env python3
"""strip-shortcut - remove what identifies the computer and the user from Windows shortcuts.

Besides its target, a .lnk file made by the Windows shell records:
- the Distributed Link Tracking data: the computer's NetBIOS name, and object IDs that carry a
  MAC address of the computer;
- a property store, with the SID of the account that made it and the target volume's GUID;
- the LinkInfo, with the target volume's serial number and label, or the network share.

None of them is needed to start the target, which the shortcut also holds as an item ID list.
The script removes all three, in place, and sets the flags asking the shell not to write tracking
data or LinkInfo again. A shortcut without an item ID list keeps its LinkInfo, the only record of
its target there. The format is described in Microsoft's [MS-SHLLINK].

Usage: strip-shortcut.py FILE.lnk...
"""

# Written with the help of Claude Opus 5.5.

import argparse
import os
import re
import struct
import sys
import uuid

HEADER_SIZE = 0x4C
LINK_CLSID = uuid.UUID("00021401-0000-0000-c000-000000000046")
FLAGS_OFFSET = 0x14
HAS_ID_LIST = 0x1
HAS_LINK_INFO = 0x2
IS_UNICODE = 0x80
# Name, relative path, working directory, arguments, icon location: in this order in the file.
STRING_FLAGS = (0x4, 0x8, 0x10, 0x20, 0x40)
FORCE_NO_LINK_INFO = 0x100
FORCE_NO_LINK_TRACK = 0x40000
TRACKER_SIGNATURE = 0xA0000003
PROPERTY_STORE_SIGNATURE = 0xA0000009
SID_RE = re.compile(r"S-1-[0-9]+(?:-[0-9]+)+")


class Error(Exception):
    pass


def parse(data):
    """Splits a shortcut into (flags, id_list, link_info, strings, blocks, tail): the parts as
    bytes, and the extra data blocks as [(signature, bytes)]."""
    if (len(data) < HEADER_SIZE or struct.unpack_from("<I", data)[0] != HEADER_SIZE
            or uuid.UUID(bytes_le=data[4:20]) != LINK_CLSID):
        raise Error("not a shell link")
    flags = struct.unpack_from("<I", data, FLAGS_OFFSET)[0]
    pos = HEADER_SIZE
    id_list = b""
    if flags & HAS_ID_LIST:
        size = 2 + struct.unpack_from("<H", data, pos)[0]
        id_list = data[pos:pos + size]
        pos += size
    link_info = b""
    if flags & HAS_LINK_INFO:
        size = struct.unpack_from("<I", data, pos)[0]
        link_info = data[pos:pos + size]
        pos += size
    start = pos
    char_size = 2 if flags & IS_UNICODE else 1
    for flag in STRING_FLAGS:
        if flags & flag:
            pos += 2 + struct.unpack_from("<H", data, pos)[0] * char_size
    strings = data[start:pos]
    blocks = []
    while True:
        size = struct.unpack_from("<I", data, pos)[0]
        if size < 4:
            pos += 4
            break
        if size < 8 or pos + size > len(data):
            raise Error(f"bad extra data block at offset {pos}")
        blocks.append((struct.unpack_from("<I", data, pos + 4)[0], data[pos:pos + size]))
        pos += size
    if pos > len(data):
        raise Error("truncated")
    return flags, id_list, link_info, strings, blocks, data[pos:]


def describe_tracker(block):
    machine = block[16:32].split(b"\0")[0].decode("ascii", "replace")
    droids = [uuid.UUID(bytes_le=block[start:start + 16]) for start in range(32, 96, 16)]
    macs = sorted({f"{d.node:012X}" for d in droids if d.version == 1})
    macs = ["-".join(mac[i:i + 2] for i in range(0, 12, 2)) for mac in macs]
    return f"machine {machine}" + (f", MAC {', '.join(macs)}" if macs else "")


def describe_property_store(block):
    # A string in the store may start at an odd offset.
    text = block.decode("utf-16-le", "replace") + block[1:].decode("utf-16-le", "replace")
    sids = sorted(set(SID_RE.findall(text)))
    return f"SID {', '.join(sids)}" if sids else "no SID"


def describe_link_info(link_info):
    link_flags, volume_offset = struct.unpack_from("<II", link_info, 8)
    if link_flags & 1:
        serial = struct.unpack_from("<I", link_info, volume_offset + 8)[0]
        return f"volume serial {serial >> 16:04X}-{serial & 0xFFFF:04X}"
    return "network share"


def strip(path):
    """Rewrites the shortcut without the identifying parts; returns their descriptions and
    whether the LinkInfo had to stay."""
    with open(path, "rb") as f:
        data = f.read()
    try:
        flags, id_list, link_info, strings, blocks, tail = parse(data)
        removed = []
        kept = []
        for signature, block in blocks:
            if signature == TRACKER_SIGNATURE:
                removed.append(f"tracking data ({describe_tracker(block)})")
            elif signature == PROPERTY_STORE_SIGNATURE:
                removed.append(f"property store ({describe_property_store(block)})")
            else:
                kept.append(block)
        new_flags = flags | FORCE_NO_LINK_TRACK
        kept_link_info = bool(link_info) and not flags & HAS_ID_LIST
        if link_info and not kept_link_info:
            removed.append(f"LinkInfo ({describe_link_info(link_info)})")
            link_info = b""
            new_flags = (new_flags & ~HAS_LINK_INFO) | FORCE_NO_LINK_INFO
    except struct.error:
        raise Error("malformed shortcut") from None
    if not removed:
        return removed, kept_link_info
    out = (data[:FLAGS_OFFSET] + struct.pack("<I", new_flags) + data[FLAGS_OFFSET + 4:HEADER_SIZE]
            + id_list + link_info + strings + b"".join(kept) + bytes(4) + tail)
    temp = f"{path}.strip-shortcut"
    with open(temp, "wb") as f:
        f.write(out)
    os.replace(temp, path)
    return removed, kept_link_info


def main():
    parser = argparse.ArgumentParser(
            description="Remove what identifies the computer and the user from Windows "
            "shortcuts, in place.")
    parser.add_argument("files", nargs="+", metavar="FILE.lnk")
    status = 0
    for path in parser.parse_args().files:
        try:
            removed, kept_link_info = strip(path)
        except (OSError, Error) as e:
            print(f"ERROR: {path}: {e}")
            status = 1
            continue
        print(f"{path}: " + ("removed " + "; ".join(removed) if removed else "nothing to remove"))
        if kept_link_info:
            print(f"{path}: kept LinkInfo, the only record of the target")
    return status


if __name__ == "__main__":
    sys.exit(main())
