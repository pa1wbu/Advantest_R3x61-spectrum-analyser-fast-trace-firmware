#!/usr/bin/env python3
"""
Makes trace reads (TBA?, TBB?) of an Advantest R3261/R3361 with firmware E20 about five times as fast,
by patching your own copies of two of its four EPROMs.

    python fast_tba_patch.py CHIP2592.bin CHIP2593.bin      the two chips, in either order
    python fast_tba_patch.py COMBINED.bin                   or one 512 KB file with all four

It writes SIS-E20-2592_fastTBA.bin and SIS-E20-2593_fastTBA.bin, each 128 KB for a 27C010. The other
two chips, 2590 and 2591, stay as they are. Your input files are not changed.

It only accepts E20, checked by SHA-256, and checks its result in the same way. This program contains
none of the firmware, only the new code.

With thanks to ShadowStacker. The idea comes from the Turbo program in EasyATE:
https://github.com/ShadowStacker/Advantest-R3361A-EasyATE

Copyright (c) 2026, Wilko, PA1WBU. BSD 2-Clause licence.
"""
import argparse
import hashlib
import os
import sys
import zlib

CHIP = 0x20000
UPPER = 0x40000          # chips 2592 (odd bytes) and 2593 (even bytes) hold the CPU's 40000-7FFFF

# address in the CPU's memory, new code (source: src/*.s)
SITES = [
    # send loop 1 (LF, LF + EOI): call the new loop
    (0x54346, "4eb90007a6804a8766166010"),
    # send loop 2 (EOI only): the same
    (0x543A6, "4eb90007a6804a8766166010"),
    # send loop 3 (CR LF, CR LF + EOI): the same
    (0x543DE, "4eb90007a6804a8766166010"),
    # trace to binary, for TBA? and TBB?
    (0x59156, 
     "2e3c0013e9444aaf000467062e3c0013f14413fc0014001045aa2f08224741f9"
     "00102a2a303c02bc3e19044701c06c027e00e64730c751c8fff023c9001045ac"
     "5589205f4239001045aa2e3c0000057a70004e75"),
    # the new send loop, in unused space
    (0x7A680, 
     "48e7c0c041f9001ac00043f9001ac00e72107e0060281e1d32873010c041661e"
     "3010c04166183010c04166123010c041660c4eb9000544404a8767087e005385"
     "6ad47e014cdf03034e7545323020464153542054424120504131574255203100"),
]

ORIGINAL = {"2592": "caafd2b9bf7a004d5c10c68b559930192192beb2846559b14e1e21fad1ec65af",
            "2593": "3b8a575db245161bf045df58e705208e4a1651dcb88b3f87e3b441ba6501620a"}
PATCHED = {"2592": "19a0025bfd57fb0f35f51e57fa5fb54299d1a1b9d4eef707c6544cc81f526724",
           "2593": "487a379b6a6bd308590fefcbfe759dda60238e34bb1dbb04a66b4cd26cb8e4c2"}


def sha(d):
    return hashlib.sha256(d).hexdigest()


def which(d):
    """('2592' or '2593', already patched?) for the contents of one chip, or None."""
    for name in ORIGINAL:
        if sha(d) == ORIGINAL[name]:
            return name, False
        if sha(d) == PATCHED[name]:
            return name, True
    return None


def read_chips(files):
    """The contents of the files, split into single chips."""
    parts = []
    for name in files:
        with open(name, "rb") as f:
            d = f.read()
        if len(d) == CHIP:
            parts.append((name, d))
        elif len(d) in (2 * CHIP, 4 * CHIP):        # pairs of chips. The halves may be in either order
            for at in range(0, len(d), 2 * CHIP):
                pair = d[at:at + 2 * CHIP]
                parts += [(name, pair[0::2]), (name, pair[1::2])]
        else:
            sys.exit(f"{name}: {len(d)} bytes. Expected 131072 (one chip) or 524288 (all four)")
    return parts


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", metavar="FILE")
    p.add_argument("--out", default=".", metavar="FOLDER", help="where to write the new images")
    a = p.parse_args()
    try:
        parts = read_chips(a.files)
    except OSError as e:
        sys.exit(str(e))

    chips = {}
    for name, d in parts:
        w = which(d)
        if w and w[1]:
            sys.exit(f"{name}: chip {w[0]} already has this patch")
        if w:
            chips[w[0]] = d
    missing = sorted(set(ORIGINAL) - set(chips))
    if missing:
        print("What was read:")
        for name, d in parts:
            w = which(d)
            print(f"  {name}: CRC32 {zlib.crc32(d):08X}, {'E20 chip ' + w[0] if w else 'not E20 chip 2592 or 2593'}")
        sys.exit(f"Chip {' and '.join(missing)} of firmware E20 not found, so nothing was written.\n"
                 "This patch only fits E20. If your chips are E20, read them again: a chip may be failing.")

    half = bytearray(2 * CHIP)
    half[0::2], half[1::2] = chips["2593"], chips["2592"]
    for at, code in SITES:
        code = bytes.fromhex(code)
        half[at - UPPER:at - UPPER + len(code)] = code
    new = {"2592": bytes(half[1::2]), "2593": bytes(half[0::2])}
    for name, d in new.items():
        if sha(d) != PATCHED[name]:
            sys.exit("the result is not what it should be, so nothing was written. Is this program complete?")

    os.makedirs(a.out, exist_ok=True)
    targets = {name: os.path.join(a.out, f"SIS-E20-{name}_fastTBA.bin") for name in new}
    for t in targets.values():
        if os.path.exists(t):
            sys.exit(f"{t} already exists, so nothing was written")
    print("Firmware E20 recognised. For your EPROM programmer:")
    for name, d in new.items():
        with open(targets[name], "wb") as f:
            f.write(d)
        print(f"  {targets[name]}: byte sum {sum(d) & 0xFFFF:04X}, CRC32 {zlib.crc32(d):08X}")
    print("Always replace both chips together, and keep the originals.")


if __name__ == "__main__":
    main()
