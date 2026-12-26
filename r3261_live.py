#!/usr/bin/env python3
"""
Live trace viewer for the Advantest R3261/R3361. It only reads: the traces and the settings.
It shows whatever is on: trace A in yellow, trace B in blue. Blank traces are left out.

    python r3261_live.py            the live picture, with the number of new sweeps per second
    python r3261_live.py bench      measures which pause between reads gives the most sweeps (chart)

It works with the original firmware as well as with the fast TBA? EPROMs, so the two can be compared.

The analyser does nothing else while it sends a trace, and it renews the trace point by point, from
left to right, as it redraws its screen. So reading without a pause gives many pictures, but each has
only a few new points, and the sweeps themselves get slower. The viewer therefore follows where the
new points are, and counts a sweep when they have gone all the way across. It finds a good pause by
itself. Where too little changes to follow that (the analyser's own max hold or average, or no noise
on the screen), it reads at a fixed pause instead, and shows the number of pictures per second.

PEAK shows the strongest signal. "above REF" means that it's off the top of the screen: the analyser
gives no right level then, so raise its reference level. If the sweep begins at 0 Hz, it leaves out the analyser's own LO there.

Keys: space = pause / go on   R = read the settings again   M = max hold on/off   Q = quit
The analyser's own keys are locked while this runs. To change something, also which traces are on:
press space here, then LCL on the analyser, make the change, and press space again. The settings and
the traces in VIEW are read again then. It also looks for changes by itself, about once a second. A trace in VIEW is read only once, as it doesn't change. If
both traces are being written, both are read each time, which takes a bit off the speed.

Needs pyvisa; 'bench' also needs matplotlib for its chart.

The version (__version__ below) is in the bottom right corner of the window and on the charts of 'bench'.
Copyright (c) 2026, Wilko, PA1WBU. BSD 2-Clause licence.
"""
import argparse
import collections
import queue
import re
import statistics
import struct
import sys
import threading
import time

__version__ = "1.0.1"
CALLSIGN = "PA1WBU"

POINTS = 701
REPLY = 2 * POINTS + 1                      # with DL4: 701 words and a line feed
DB_DIV = [10, 5, 2, 1, 0.5, 0.2, 0.1]       # what DD? answers
MODES = {0: "write", 1: "view", 2: "blank", 3: "norm", 4: "A-DL", 5: "A-B", 6: "B-A"}      # TA? and TB?, first digit


class Analyser:
    def __init__(self, addr):
        import pyvisa
        self.error = pyvisa.errors.VisaIOError
        self.rm = pyvisa.ResourceManager()
        self.i = self.rm.open_resource(f"GPIB0::{addr}::INSTR")
        self.i.timeout = 5000
        self.reply_ending = None
        self.asked = None                   # "A" or "B" after TBA? or TBB?: a bare read gives that trace
        self.model = self.text("TYP?")
        ending = int(self.text("$RMWH1045A4")[:2], 16) if self.firmware() == "E20" else 0x0B
        self.reply_ending = {0x0B: "DL3", 0x0F: "DL4"}.get(ending)
        self.i.write("DL4")                 # line feed with EOI

    def firmware(self):
        """The version, as the firmware keeps it at the start of its settings."""
        try:
            return bytes.fromhex(self.text("$RMLH180000")).decode("latin1").strip()
        except ValueError:
            return "?"

    def text(self, q):
        self.asked = None
        self.i.read_termination = "\n"
        return self.i.query(q).strip()

    def num(self, q):
        r = self.text(q)
        m = re.search(r"[-+]?\s*\d+\.?\d*(E[-+]?\d+)?\s*$", r)
        if not m:
            raise ValueError(f"unexpected answer {r!r} to {q}")
        return float(m.group().replace(" ", ""))

    ASK = dict(start="FA?", stop="FB?", ref="RL?", dd="DD?", dv="DV?", unit="UN?", rbw="RB?", vbw="VB?", sweep="SW?", att="AT?")

    def settings(self):
        s = {k: self.num(q) for k, q in self.ASK.items()}
        s["db"] = DB_DIV[int(s["dd"])] if 0 <= s["dd"] < len(DB_DIV) else 10
        s["modes"], s["extra"] = {}, {}
        for t in "AB":                      # two digits: what the trace shows, and 1 = max hold or 2 = average
            d = re.sub(r"\D", "", self.text(f"T{t}?"))
            s["modes"][t] = MODES.get(int(d[-2:][0]) if d else 0, "?")
            s["extra"][t] = {"1": " max hold", "2": " average"}.get(d[-1:], "") if len(d) > 1 else ""
        s["traces"] = [self.text("TA?"), self.text("TB?")]
        s["divs"] = (12 if s["dv"] else 8) if s["db"] == 10 else 10
        return s

    def changed(self, s, turn):
        """Has someone changed the analyser? What moves the scales is asked each time, the rest in turns."""
        rest = [k for k in self.ASK if k not in ("start", "stop", "ref")]
        for k in ("start", "stop", "ref", rest[turn % len(rest)]):
            if self.num(self.ASK[k]) != s[k]:
                return True
        return self.text(("TA?", "TB?")[turn % 2]) != s["traces"][turn % 2]

    def trace(self, t="A"):
        """A trace as bytes. After one TBA? or TBB?, every further read gives that trace again."""
        if self.asked != t:
            self.i.write(f"TB{t}?")
            self.asked = t
        self.i.read_termination = None      # the data may contain line feeds, so only EOI ends it
        d = self.i.read_raw()
        if len(d) != REPLY:
            self.asked = None
            raise ValueError(f"a trace had {len(d)} bytes instead of {REPLY}")
        return d[:-1]

    def close(self):
        try:
            self.text("TYP?")               # so that a later read doesn't get a trace
            if self.reply_ending:
                self.i.write(self.reply_ending)
            self.i.control_ren(6)           # back to local
        except Exception:
            pass
        self.rm.close()


def moving(s):
    """The traces that change with each sweep."""
    return [t for t, m in s["modes"].items() if m not in ("view", "blank")]


def level(s, count):
    """dBm for a count of the trace, or None if the screen isn't in dBm."""
    return None if s["unit"] else s["ref"] + (count - 400) / 400 * s["db"] * s["divs"]


class Sweeps:
    """Follows the renewal of the trace, which goes from left to right and starts again at the left."""
    def __init__(self):
        self.last, self.at, self.count = None, 0, 0
        self.dense = collections.deque(maxlen=12)   # how many of the points that should be new have changed
        self.follows = True

    def add(self, d):
        """How much of a sweep is new in this trace: 0 to 1. A longer gap than one sweep still says 1."""
        last, self.last = self.last, d
        if last is None:
            return 0.0
        part, changed = self.step(last, d)
        self.dense.append(changed / max(20, part * POINTS))
        if len(self.dense) >= 6:            # with noise it's nearly all of them, in max hold only a few
            self.follows = statistics.mean(self.dense) > (0.3 if self.follows else 0.5)
        return part

    def step(self, last, d):
        if last == d:
            return 0.0, 0
        changed = [k for k in range(POINTS) if d[2 * k:2 * k + 2] != last[2 * k:2 * k + 2]]
        behind = [k for k in changed if k <= self.at]
        was = self.at
        if behind:                          # it has started again at the left
            self.count += 1
            self.at = behind[-1]
            return (POINTS - 1 - was + self.at) / (POINTS - 1), len(changed)
        self.at = changed[-1]
        return (self.at - was) / (POINTS - 1), len(changed)


def peak(s, v):
    """The point with the strongest signal, or None. A sweep that begins at 0 Hz has a spike at its left edge: that's the
    analyser's own LO, not a signal. It isn't always in the same place, so look for it and begin where it ends."""
    first = 0
    if s["start"] <= max(2 * s["rbw"], 0.002 * (s["stop"] - s["start"])):
        edge = max(range(POINTS // 40), key=lambda k: v[k])
        floor = statistics.median(v) + 40                   # a tenth of the screen above the noise
        if v[edge] > floor:
            first = edge
            while first < POINTS - 1 and (v[first] > floor or v[first + 1] > floor):
                first += 1
    return max(range(first, POINTS), key=lambda k: v[k]) if first < POINTS - 1 else None


def eng(v, unit):
    for f, p in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ")):
        if abs(v) >= f:
            return f"{v / f:.6g} {p}{unit}"
    return f"0 {unit}"


# ---------------------------------------------------------------- bench
def bench(an, a):
    s = an.settings()
    print(f"r3261_live.py {__version__}: {an.model}, firmware {an.firmware()}, {eng(s['start'], 'Hz')} to {eng(s['stop'], 'Hz')}, sweep {eng(s['sweep'], 's')}")
    if not moving(s):
        raise ValueError("neither trace is being written. Put one in WRITE")
    which = moving(s)[0]
    print(f"trace {which}")
    print("pause    trace read    reads/s    whole sweeps/s")
    rows, unsure = [], False
    for pause in (0, 20, 40, 60, 80, 100, 125, 150, 200, 300):
        sweeps, ms = Sweeps(), []
        for _ in range(3):                  # let it settle, and find out where the renewal is
            time.sleep(pause / 1000)
            sweeps.add(an.trace(which))
        sweeps.count = 0
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < a.seconds:
            time.sleep(pause / 1000)
            t = time.perf_counter()
            d = an.trace(which)
            ms.append(1000 * (time.perf_counter() - t))
            sweeps.add(d)
        took = time.perf_counter() - t0
        unsure = not sweeps.follows         # the last one counts: without a pause, little changes anyway
        rows.append((pause, statistics.median(ms), len(ms) / took, sweeps.count / took))
        print(f"{pause:3d} ms    {rows[-1][1]:6.1f} ms    {rows[-1][2]:7.1f}    {rows[-1][3]:7.1f}")
    if unsure:
        raise ValueError("too few points change to count sweeps. Switch off max hold and average, and keep some noise on the screen")
    best = max(rows, key=lambda r: r[3])
    print(f"\nbest: {best[3]:.1f} whole sweeps per second, with a pause of {best[0]} ms")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    f, x = plt.subplots(figsize=(8, 4.5), layout="constrained")
    x.plot([r[0] for r in rows], [r[2] for r in rows], "o--", color="#999999", label="reads")
    x.plot([r[0] for r in rows], [r[3] for r in rows], "o-", color="#2e9e5b", lw=2, label="whole sweeps")
    x.annotate(f"{best[3]:.1f} per second", (best[0], best[3]), xytext=(0, 10), textcoords="offset points", ha="center")
    x.set(title=f"{an.model}: trace read {best[1]:.0f} ms, sweep {eng(s['sweep'], 's')}", xlabel="pause between reads (ms)", ylabel="per second",
          ylim=(0, 1.5 * best[3] + 1))
    x.grid(alpha=.3)
    x.legend()
    name = f"bench-{time.strftime('%Y%m%d-%H%M%S')}.png"
    f.text(0.995, 0.005, f"V {__version__}  \u00b7  {CALLSIGN}", ha="right", va="bottom", fontsize=7, color="#888888")
    f.savefig(name, dpi=130)
    print("chart:", name)


# ---------------------------------------------------------------- live
class Reader(threading.Thread):
    """All GPIB traffic of the live picture. The window gets the results through a queue."""
    def __init__(self, an):
        super().__init__(daemon=True)
        self.an, self.out = an, queue.Queue()
        self.stop, self.paused, self.refresh = threading.Event(), threading.Event(), threading.Event()

    def run(self):
        try:
            self.refresh.set()
            pause, sweeps, errors, live, s, turn, checked = 0.1, Sweeps(), 0, [], None, 0, 0
            while not self.stop.is_set():
                try:
                    if s and not self.paused.is_set() and time.perf_counter() - checked > 1:
                        checked, turn = time.perf_counter(), turn + 1
                        if self.an.changed(s, turn):
                            self.refresh.set()
                    if self.refresh.is_set():
                        self.refresh.clear()
                        s = self.an.settings()
                        self.out.put(("settings", s))
                        live, sweeps, pause = moving(s), Sweeps(), min(2.0, max(0.1, s["sweep"]))
                        still = {t: self.an.trace(t) for t, m in s["modes"].items() if m == "view"}
                        self.out.put(("traces", still, [], pause, False))
                    if self.paused.is_set() or not live:
                        time.sleep(0.05)
                        continue
                    d, ms = {}, []
                    for t in live:
                        begin = time.perf_counter()
                        d[t] = self.an.trace(t)
                        ms.append(1000 * (time.perf_counter() - begin))
                    errors = 0
                except (ValueError, self.an.error) as e:
                    errors += 1
                    if errors == 3:
                        raise
                    self.out.put(("note", str(e)))
                    self.an.asked = None
                    if not live:
                        self.refresh.set()
                    continue
                before = sweeps.count
                followed = sweeps.follows
                part = sweeps.add(d[live[0]])
                # one read for each sweep: less than a whole one makes the pause longer, otherwise a bit shorter,
                # and much shorter if it's long
                if sweeps.follows:
                    step = max(0.04, pause / 3) * (1 - part) if part < 0.97 else -max(0.002, (pause - 0.12) / 10)
                    pause = min(2.0, max(0.02, pause + step))
                else:
                    pause = min(2.0, s["sweep"] + 0.05 * len(live))
                if sweeps.follows != followed:
                    self.out.put(("follows", sweeps.follows))
                self.out.put(("traces", d, ms, pause, sweeps.count > before or not sweeps.follows))
                self.stop.wait(pause)
        except Exception as e:
            self.out.put(("dead", str(e)))


class Window:
    BG, FG, GRID, HOLD, BRAND = "#0b0a08", "#ece6cf", "#4a463c", "#ff8a65", "#d7192d"
    DIM = "#7d7666"                         # key help and version: readable, but in the background
    COLOURS = {"A": "#ffd000", "B": "#33a8ff"}

    def __init__(self, an):
        import tkinter as tk
        self.an, self.s, self.now, self.hold, self.note = an, None, {}, None, ""
        self.follows = True                 # False: it counts pictures, not sweeps
        self.main = "A"                     # the trace that PEAK and max hold go by
        self.new, self.ms, self.pause = collections.deque(), collections.deque(maxlen=20), 0
        self.root = tk.Tk()
        self.root.title(f"{an.model} live")
        self.root.configure(bg=self.BG)
        self.root.minsize(900, 500)         # smaller, and the texts would run into each other
        self.c = tk.Canvas(self.root, width=1000, height=640, bg=self.BG, highlightthickness=0)
        self.c.pack(fill="both", expand=True)
        self.c.bind("<Configure>", lambda e: self.frame())
        self.root.bind("<Key>", self.key)
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
        self.reader = Reader(an)
        self.reader.start()
        self.root.after(10, self.tick)

    def key(self, e):
        k = e.keysym.lower()
        if k == "q":
            self.root.destroy()
        elif k == "space":
            p = self.reader.paused
            if p.is_set():
                self.reader.refresh.set()   # something may have been changed meanwhile
                p.clear()
            else:
                p.set()
            self.new.clear()
        elif k == "r":
            self.reader.refresh.set()
        elif k == "m":
            self.hold = None if self.hold else list(self.now.get(self.main) or [0] * POINTS)
            self.frame()

    def box(self):
        return 60, 92, max(200, self.c.winfo_width() - 30), max(200, self.c.winfo_height() - 70)

    def frame(self):
        """Everything that only changes with the settings or the size."""
        c, (x0, y0, x1, y1) = self.c, self.box()
        c.delete("all")
        divs = self.s["divs"] if self.s else 8
        for k in range(11):
            x = x0 + (x1 - x0) * k / 10
            c.create_line(x, y0, x, y1, fill=self.GRID, dash=(1, 3))
        for k in range(divs + 1):
            y = y0 + (y1 - y0) * k / divs
            c.create_line(x0, y, x1, y, fill=self.GRID, dash=(1, 3))
        c.create_rectangle(x0, y0, x1, y1, outline=self.FG)
        f = ("Consolas", 12)
        self.hold_line = c.create_line(0, 0, 0, 0, fill=self.HOLD)
        self.lines = {t: c.create_line(0, 0, 0, 0, fill=self.COLOURS[t]) for t in sorted("AB", key=lambda t: t == self.main)}
        self.rate = c.create_text(x1, 14, anchor="ne", fill=self.FG, font=("Consolas", 16, "bold"))
        self.info = c.create_text(x1, 40, anchor="ne", fill=self.FG, font=("Consolas", 10))
        self.peak = c.create_text((x0 + x1) / 2, 14, anchor="n", fill=self.COLOURS[self.main], font=f)
        big, small = ("Arial", 16, "bold"), ("Arial", 12)
        b = c.create_text(x0, 8, anchor="nw", fill=self.BRAND, font=big, text="Advantest")
        lower = self.descent(big) - self.descent(small)         # so that both stand on the same line
        c.create_text(c.bbox(b)[2] + 6, c.bbox(b)[3] - lower, anchor="sw", fill=self.BRAND, font=small, text=self.an.model)
        c.create_text(x1, y1 + 34, anchor="ne", fill=self.DIM, font=("Consolas", 10), text=f"V {__version__}  \u00b7  {CALLSIGN}")
        if self.s:
            s, x = self.s, x1
            for t in "BA":
                if s["modes"][t] != "blank":
                    x = c.bbox(c.create_text(x, 64, anchor="ne", fill=self.COLOURS[t], font=f, text=f"{t}_{s['modes'][t]}{s['extra'][t]}"))[0] - 14
            if self.hold:
                c.create_text(x, 64, anchor="ne", fill=self.HOLD, font=f, text="PC max hold")
            c.create_text(x0, 42, anchor="nw", fill=self.FG, font=f, text=f"REF {s['ref']:g}{'' if s['unit'] else ' dBm'}\n{s['db']:g} dB/   ATT {s['att']:g} dB")
            c.create_text(x0, y1 + 8, anchor="nw", fill=self.FG, font=f, text=f"START {eng(s['start'], 'Hz')}")
            c.create_text(x1, y1 + 8, anchor="ne", fill=self.FG, font=f, text=f"STOP {eng(s['stop'], 'Hz')}")
            c.create_text((x0 + x1) / 2, y1 + 8, anchor="n", fill=self.FG, font=f,
                          text=f"RBW {eng(s['rbw'], 'Hz')}   VBW {eng(s['vbw'], 'Hz')}   SWP {eng(s['sweep'], 's')}")
        c.create_text(x0, y1 + 34, anchor="nw", fill=self.DIM, font=("Consolas", 10), text="space pause / go on   R settings   M max hold   Q quit")
        self.draw()

    def descent(self, font):
        return int(self.root.tk.call("font", "metrics", font, "-descent"))

    def points(self, v):
        x0, y0, x1, y1 = self.box()
        dx, dy = (x1 - x0) / (POINTS - 1), (y1 - y0) / 400
        return [q for i, n in enumerate(v) for q in (x0 + i * dx, max(y0, y1 - n * dy))]

    def draw(self):
        c = self.c
        for t, line in self.lines.items():
            c.coords(line, *(self.points(self.now[t]) if t in self.now else (0, 0, 0, 0)))
        v = self.now.get(self.main)
        at = peak(self.s, v) if v and self.s else None
        if at is None:
            c.itemconfigure(self.peak, text="")
        else:
            l, over = level(self.s, v[at]), v[at] > 400
            if over:                        # off the top: the level is wrong there, and the top is flat. Take its middle
                a = b = at
                while a > 0 and v[a - 1] > 400:
                    a -= 1
                while b < POINTS - 1 and v[b + 1] > 400:
                    b += 1
                at = (a + b) // 2
            where = self.s["start"] + (self.s["stop"] - self.s["start"]) * at / (POINTS - 1)
            c.itemconfigure(self.peak, text=f"PEAK {where / 1e6:.4f} MHz" + ("   above REF" if over else "" if l is None else f"   {l:.1f} dBm"))
        c.coords(self.hold_line, *(self.points(self.hold) if self.hold else (0, 0, 0, 0)))
        now = time.perf_counter()
        while self.new and now - self.new[0] > 5:
            self.new.popleft()
        n = len(self.new)
        rate = (n - 1) / (self.new[-1] - self.new[0]) if n > 2 else 0
        still = self.s and not moving(self.s)
        c.itemconfigure(self.rate, text="PAUSED" if self.reader.paused.is_set() else "STILL" if still else f"{rate:.1f} {'sweeps' if self.follows else 'pictures'}/s")
        if self.note:
            c.itemconfigure(self.info, text=self.note)
        elif still:
            c.itemconfigure(self.info, text="no trace in WRITE")
        elif self.ms:
            c.itemconfigure(self.info, text=f"trace read {statistics.median(self.ms):.0f} ms, pause {1000 * self.pause:.0f} ms")

    def tick(self):
        fresh = False
        while True:
            try:
                m = self.reader.out.get_nowait()
            except queue.Empty:
                break
            if m[0] == "traces":
                self.note, self.pause, fresh = "", m[3], True
                self.ms.extend(m[2])
                self.now.update({t: struct.unpack(f">{POINTS}H", d) for t, d in m[1].items()})
                if m[4]:
                    self.new.append(time.perf_counter())
                if self.hold and self.main in m[1]:
                    self.hold = [max(p) for p in zip(self.hold, self.now[self.main])]
            elif m[0] == "follows":
                self.follows = m[1]
                self.new.clear()
            elif m[0] == "settings":
                self.s, self.now, self.ms = m[1], {}, collections.deque(maxlen=20)
                self.follows = True
                self.new.clear()
                on = moving(self.s) or [t for t, x in self.s["modes"].items() if x == "view"] or ["A"]
                self.main = on[0]
                self.hold = [0] * POINTS if self.hold else None     # the old one may not fit the new settings
                self.frame()
            else:
                self.note = ("STOPPED: " if m[0] == "dead" else "") + m[1][:90]
        self.draw() if fresh or self.note or self.reader.paused.is_set() else None
        self.root.after(10, self.tick)

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self.reader.stop.set()
            self.reader.join(8)             # let the last read end before the port is closed


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", nargs="?", choices=["live", "bench"], default="live")
    p.add_argument("--version", action="version", version=f"r3261_live.py {__version__}")
    p.add_argument("--an", type=int, default=27, help="analyser GPIB address")
    p.add_argument("--seconds", type=float, default=5, help="bench: time for each pause")
    a = p.parse_args()
    an = Analyser(a.an)
    try:
        bench(an, a) if a.cmd == "bench" else Window(an).run()
    except (ValueError, an.error) as e:
        sys.exit(f"Stopped: {e}")
    except KeyboardInterrupt:
        pass
    finally:
        an.close()


if __name__ == "__main__":
    main()
