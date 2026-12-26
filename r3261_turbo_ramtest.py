#!/usr/bin/env python3
"""
RAM test of a faster TBA? answer for the Advantest R3261/R3361 with firmware E20. No EPROMs are changed.

It loads a 142-byte 68000 routine into unused working RAM at 0x136000 and points the firmware's
"which routine answers the next read" variable (0x104598) at it. Trace reads are then timed and
compared, byte for byte, with the firmware's own TBA? answer. A power cycle removes everything.

    python r3261_turbo_ramtest.py check      only reads: firmware version, code, free RAM
    python r3261_turbo_ramtest.py run        the test (saves and re-checks the calibration EEPROM)

What 'run' writes, all in volatile RAM, and all put back at the end:
    0x136000-0x13608F   the routine
    0x10D66E            end of the firmware's free memory, 137000 -> 136000, so that it keeps out
    0x104598            address of the answer routine
The calibration EEPROM (0x1A0000-0x1A3FFF) is never written, but it has no write protection, so
'run' saves it to a file first and compares it again afterwards.

With thanks to ShadowStacker, whose EasyATE showed how to run a program of one's own in this analyser:
https://github.com/ShadowStacker/Advantest-R3361A-EasyATE

Copyright (c) 2026, Wilko, PA1WBU. BSD 2-Clause licence.

If the analyser hangs: switch it off and on. Needs pyvisa; matplotlib is optional (plot).
"""
import argparse
import hashlib
import re
import statistics
import struct
import sys
import time

CODE = bytes.fromhex(
    "600000060000000048e7c4c452b90013600443f90013e94441f900102a2a303c"
    "02bc3e19044701c06c027e00e64730c751c8fff04bf900102a2a3a3c057941f9"
    "001ac00043f9001ac00e72107e0060281e1d32873010c041661e3010c0416618"
    "3010c04166123010c041660c4eb9000544404a8767067e0051cdffd613f90010"
    "2fa300102a2a4cdf23237e014e75")

AT = 0x136000            # the routine; its call counter is at AT + 4
CALLS = AT + 4
ANSWER = 0x104598        # address of the routine that answers the next read
LIMIT = 0x10D66E         # end of the firmware's free memory ...
TOP = 0x10D672           # ... and how far that is used at the moment
LIMIT_NORMAL = 0x137000
DELIM = 0x1045A4         # reply ending: 0B = CR LF (DL3, power-on), 0F = LF + EOI (DL4)
EEPROM, EEPROM_SIZE = 0x1A0000, 0x4000
POINTS = 701
REPLY = 2 * POINTS + 1   # TBA? with DL4: 701 words and a line feed

# the parts of the firmware that this test relies on, and the SHA-256 of all of them in E20
RELIES_ON = [(0x542C4, 0x5449C), (0x58FB8, 0x58FD8), (0x59154, 0x591E4), (0x71870, 0x71888)]
E20_SHA = "be5a3c982d162a1fe6eb7ad51053d81934fa4fd28fc874ffcbe5664558a56dc8"


class Stop(Exception):
    pass


class Analyser:
    def __init__(self, addr):
        import pyvisa
        self.visa_error = pyvisa.errors.VisaIOError
        self.rm = pyvisa.ResourceManager()
        self.i = self.rm.open_resource(f"GPIB0::{addr}::INSTR")
        self.i.timeout = 10000

    def write(self, cmd):
        self.i.write(cmd)

    def ask(self, cmd):
        """A text answer, up to the line feed."""
        self.i.read_termination = "\n"
        return self.i.query(cmd).strip()

    def long(self, a):
        """Read 4 bytes of the analyser's memory."""
        r = self.ask(f"$RMLH{a:X}")
        if not re.fullmatch(r"[0-9A-F]{8}", r):
            raise Stop(f"unexpected answer {r!r} to $RMLH{a:X}")
        return int(r, 16)

    def block(self, a, n):
        return b"".join(struct.pack(">I", self.long(a + i)) for i in range(0, n, 4))

    def poke(self, a, v):
        """Write 4 bytes, only to the places listed above, and read them back."""
        if not (AT <= a < AT + 0x100 or a == LIMIT):
            raise Stop(f"refusing to write to {a:X}")
        self.write(f"$WMLH{a:X},{v:08X}")
        got = self.long(a)
        if got != v:
            raise Stop(f"wrote {v:08X} to {a:X}, but read back {got:08X}")

    def answer_from_ram(self):
        # not read back: a $RM question would point it at the firmware's own routine again
        self.write(f"$WMLH{ANSWER:X},{AT:08X}")

    def read(self):
        """A bare read up to EOI: the data may contain line feeds."""
        self.i.read_termination = None
        return self.i.read_raw()

    def close(self):
        try:
            self.i.control_ren(6)        # back to local
        except Exception:
            pass
        self.rm.close()


def check(an):
    print("model        :", an.ask("TYP?"))
    code = b"".join(an.block(a, b - a) for a, b in RELIES_ON)
    version = re.search(rb"[A-Z]\d\d [A-Z][a-z]{2} [ \d]\d \d\d:\d\d \d{4}", code)
    print("firmware     :", version.group().decode() if version else "not recognised at the E20 address")
    if hashlib.sha256(code).hexdigest() != E20_SHA:
        raise Stop("this is not the E20 firmware that the test was made for (or a read went wrong). Nothing was written.")
    print("               all code that the test relies on is as in the E20 dump")
    limit, top = an.long(LIMIT), an.long(TOP)
    print(f"free memory  : {top:06X}-{limit:06X}")
    if limit != LIMIT_NORMAL:
        raise Stop(f"the memory limit is {limit:06X} instead of {LIMIT_NORMAL:06X}. If an earlier run was cut short, "
                   "switch the analyser off and on. Nothing was written.")
    if not 0x10D67A <= top <= AT - 0x4000:
        raise Stop("the firmware uses more memory than expected. Nothing was written.")


def eeprom(an, what):
    out = bytearray()
    for i in range(0, EEPROM_SIZE, 4):
        out += struct.pack(">I", an.long(EEPROM + i))
        if i % 512 == 0:
            print(f"\r{what}: {100 * i // EEPROM_SIZE:3d}%", end="", flush=True)
    print(f"\r{what}: done")
    return bytes(out)


def eeprom_ok(d):
    w = struct.unpack(">8192H", d)
    n, at = (0x290, 0x520) if w[0x3FD0 // 2] == 0x1111 else (0x280, 0x500)
    return sum(w[:n]) & 0xFFFF == w[at // 2]


def timed_reads(an, n, want):
    ms = []
    for k in range(n):
        t = time.perf_counter()
        d = an.read()
        ms.append(1000 * (time.perf_counter() - t))
        if d != want:
            bad = sum(a != b for a, b in zip(d, want)) + abs(len(d) - len(want))
            raise Stop(f"read {k + 1}: {bad} of {len(want)} bytes differ from the first trace")
    return ms


def plot(name, ref, rom_ms, ram_ms, what):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("(no matplotlib, so no plot)")
        return
    f, (a, b) = plt.subplots(2, 1, figsize=(9, 6.5), height_ratios=[3, 1], layout="constrained")
    v = struct.unpack(f">{POINTS}H", ref[:-1])
    a.plot(v, lw=1, color="#2a6fbb")
    a.set(title=f"{what}: trace A, identical from ROM and RAM", xlabel="point", ylabel="count (400 = reference level)", xlim=(0, 700), ylim=(0, 408))
    a.grid(alpha=.3)
    m = [statistics.median(ram_ms), statistics.median(rom_ms)]
    bars = b.barh(["RAM routine", "firmware E20"], m, color=["#2e9e5b", "#999999"])
    b.bar_label(bars, [f"{x:.0f} ms" for x in m], padding=4)
    b.set(xlabel="time for one trace read (median)", xlim=(0, max(m) * 1.15))
    f.savefig(name, dpi=130)
    print("plot         :", name)


def run(an, a):
    check(an)
    if not a.yes and input("\nLoad the test routine into RAM? Type YES: ").strip() != "YES":
        raise Stop("nothing was written")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    before = eeprom(an, "saving the calibration EEPROM")
    name = f"eeprom-before-ramtest-{stamp}.bin"
    with open(name, "wb") as f:
        f.write(before)
    if not eeprom_ok(before):
        raise Stop(f"the checksum of the EEPROM copy ({name}) is wrong. Read error? Nothing was written to the analyser.")
    print("saved        :", name, "(checksum correct)")

    code = CODE + bytes(-len(CODE) % 4)
    old_ram = an.block(AT, len(code))
    delim = an.long(DELIM) >> 24
    trigger = re.search(r"(\d+)\s*$", an.ask("TM?"))
    trigger = int(trigger.group(1)) if trigger else None
    loaded, failed = False, None
    try:
        an.write("DL4")
        an.write("SI")                  # single sweep, so that the trace stands still
        an.write("SR")
        time.sleep(a.settle)

        loaded = True
        an.poke(LIMIT, AT)
        for i in range(0, len(code), 4):
            an.poke(AT + i, struct.unpack(">I", code[i:i + 4])[0])
        if an.block(AT, len(code)) != code:
            raise Stop("the routine did not read back correctly")
        print(f"loaded       : {len(CODE)} bytes at {AT:06X}, verified")

        # the firmware's own answer. After TBA?, every further read gives the trace again
        an.write("TBA?")
        ref = an.read()
        if len(ref) != REPLY or ref[-1:] != b"\n":
            raise Stop(f"TBA? gave {len(ref)} bytes instead of {REPLY}")
        rom_ms = timed_reads(an, a.reads, ref)
        print(f"firmware     : {a.reads} reads, median {statistics.median(rom_ms):.1f} ms")

        # now the RAM routine. The $RM question first: should a read come before the analyser has
        # carried out the write, it gives that short old answer, and not a trace from the ROM
        an.long(CALLS)
        an.answer_from_ram()
        for _ in range(20):
            d = an.read()
            if len(d) > 100:
                break
            time.sleep(0.05)
        if d != ref:
            raise Stop(f"the first answer from RAM ({len(d)} bytes) differs from the firmware's")
        ram_ms = timed_reads(an, a.reads, ref)
        calls = an.long(CALLS)
        print(f"RAM routine  : {a.reads} reads, median {statistics.median(ram_ms):.1f} ms, "
              f"{statistics.median(rom_ms) / statistics.median(ram_ms):.1f} times as fast")
        print(f"               the routine counted {calls} calls, expected {a.reads + 1}")
        if calls != a.reads + 1:
            raise Stop("the call count is wrong, so some answers did not come from the RAM routine")
        an.write("TBA?")
        if an.read() != ref:
            raise Stop("the firmware's trace changed during the test, so the comparison means nothing")
        print(f"traces       : all {2 * a.reads + 3} are byte for byte the same")
        plot(f"ramtest-{stamp}.png", ref, rom_ms, ram_ms, an.ask("TYP?"))
    except (Stop, an.visa_error, OSError) as e:
        failed = e
    finally:
        try:
            if loaded:
                an.long(TOP)            # any question points the answer back into the ROM: first of all
                for i in range(0, len(code), 4):
                    an.poke(AT + i, struct.unpack(">I", old_ram[i:i + 4])[0])
                an.poke(LIMIT, LIMIT_NORMAL)
                print("cleaned up   : RAM is as it was before")
            if delim == 0x0B:
                an.write("DL3")
            elif delim != 0x0F:
                print("note         : the reply ending is now DL4; it was something else before")
            if trigger == 0:
                an.write("FR")
        except (Stop, an.visa_error, OSError) as e:
            raise Stop(f"{failed or 'the test itself went well'}\nCleaning up failed ({e}).\n"
                       "Switch the analyser off and on; that removes the routine.") from None
    after = eeprom(an, "checking the calibration EEPROM")
    if after != before:
        raise Stop(f"THE EEPROM HAS CHANGED (or was misread). Read it again; the copy from before is {name}")
    print("EEPROM       : unchanged")
    if failed:
        raise Stop(str(failed))
    print("\nPASSED")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["check", "run"])
    p.add_argument("--an", type=int, default=27, help="analyser GPIB address")
    p.add_argument("--reads", type=int, default=20, help="timed reads of each kind")
    p.add_argument("--settle", type=float, default=3.0, help="seconds to wait for the single sweep")
    p.add_argument("--yes", action="store_true", help="don't ask before writing")
    a = p.parse_args()
    if a.reads < 1:
        p.error("--reads must be at least 1")
    an = Analyser(a.an)
    try:
        run(an, a) if a.cmd == "run" else check(an)
    except Stop as e:
        sys.exit(f"\nSTOPPED: {e}")
    except an.visa_error as e:
        sys.exit(f"\nGPIB ERROR: {e}\nIf the analyser no longer reacts, switch it off and on.")
    finally:
        an.close()


if __name__ == "__main__":
    main()
