#!/usr/bin/env python3
"""
Compares the upper half of the firmware in an Advantest R3261/R3361 (0x40000-0x7FFFF, the chips
labelled 2592 and 2593) with two EPROM images, over GPIB. It only reads.

    python r3261_rom_check.py 2592.bin 2593.bin            all 256 KB
    python r3261_rom_check.py 2592.bin 2593.bin --quick    only the parts that the fast TBA? patch
                                                           changes, and the blank area behind them
    --time    also time 20 trace reads
2592 holds the odd bytes and 2593 the even ones. Needs pyvisa.
"""
import argparse
import re
import statistics
import struct
import sys
import time

BASE, SIZE = 0x40000, 0x40000
QUICK = [(0x54300, 0x54450), (0x59100, 0x59200), (0x7A640, 0x7A740)]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("odd", help="image of chip 2592")
    p.add_argument("even", help="image of chip 2593")
    p.add_argument("--an", type=int, default=27, help="analyser GPIB address")
    p.add_argument("--quick", action="store_true")
    p.add_argument("--time", action="store_true")
    a = p.parse_args()
    odd, even = open(a.odd, "rb").read(), open(a.even, "rb").read()
    if len(odd) != SIZE // 2 or len(even) != SIZE // 2:
        sys.exit("each image must have 131072 bytes")
    want = bytearray(SIZE)
    want[0::2], want[1::2] = even, odd

    import pyvisa
    rm = pyvisa.ResourceManager()
    i = rm.open_resource(f"GPIB0::{a.an}::INSTR")
    i.timeout = 10000
    try:
        i.read_termination = "\n"
        print("model   :", i.query("TYP?").strip())
        todo = [x for lo, hi in (QUICK if a.quick else [(BASE, BASE + SIZE)]) for x in range(lo, hi, 4)]
        bad, start = [], time.time()
        for n, x in enumerate(todo):
            w = struct.unpack(">I", want[x - BASE:x - BASE + 4])[0]
            for _ in range(3):                      # a difference is read again before it counts
                r = i.query(f"$RMLH{x:X}").strip()
                if re.fullmatch("[0-9A-F]{8}", r) and int(r, 16) == w:
                    break
            else:
                bad.append(x)
                if len(bad) <= 10:
                    print(f"\r  {x:06X}: analyser {r}, images {w:08X}      ")
            if n % 256 == 0:
                left = (time.time() - start) / (n + 1) * (len(todo) - n)
                print(f"\r{100 * n // len(todo):3d}%, {left / 60:.1f} min left   ", end="", flush=True)
        print(f"\rcompared: {4 * len(todo)} bytes, {len(bad)} of {len(todo)} places differ")
        if a.time:
            i.write("DL4")
            i.write("TBA?")
            i.read_termination = None
            ms = []
            for n in range(21):
                t = time.perf_counter()
                d = i.read_raw()
                ms.append(1000 * (time.perf_counter() - t))
                if len(d) != 1403:
                    sys.exit(f"a trace had {len(d)} bytes instead of 1403")
            i.write("DL3")                          # the power-on setting
            print(f"trace   : {statistics.median(ms[1:]):.1f} ms per read (median of 20)")
        print("SAME" if not bad else "DIFFERENT")
    finally:
        try:
            i.control_ren(6)
        except Exception:
            pass
        rm.close()
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
