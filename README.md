# Fast trace reads for the Advantest R3261 / R3361 (firmware E20)

Reading a trace from these analysers over GPIB takes about 120 ms, and the analyser does nothing else meanwhile.
Nearly all of that time goes into slow code, not into the bus. This patch changes 208 bytes in two of the four
EPROMs. A trace read then takes about 23 ms, and a live picture on the PC gets 9 to 10 whole sweeps per second.

Written by Wilko, PA1WBU, together with Claude (Anthropic).

## Thank you, ShadowStacker

**This project exists because of [ShadowStacker/Advantest-R3361A-EasyATE](https://github.com/ShadowStacker/Advantest-R3361A-EasyATE).**
EasyATE is control software for the R3361A, written in Rust. Its author found out why these analysers are so slow over
GPIB, and wrote "Turbo": a small program that runs inside the analyser, from RAM, and sends up to 16 sweeps a second
instead of 4. All of it is openly documented. The idea of a faster trace conversion and a tighter send loop
comes from there. This project puts a small part of that idea into the EPROMs, for firmware E20.

If you have firmware F00 (March 1994), use EasyATE itself: it needs no new EPROMs, and it's faster still.

## Results

![Whole sweeps per second against the pause between reads, on the same R3361B before and after the patch](docs/before_after.png)

50 ms sweep, Keysight 82357B, full span (0 to 3.6 GHz) unless it says otherwise:

| | Original E20 | Patched |
| --- | --- | --- |
| R3361B: one trace read (`TBA?`, 1403 bytes) | 120 ms | 23 ms |
| R3361B: whole sweeps per second (`r3261_live.py bench`) | 5.0 | 9.5 |
| R3361B: the same in a span of 2 MHz, at 3.5 GHz | 3.8 | 6.5 |
| R3261B: one trace read | 120.8 ms | 23.1 ms |
| R3261B: whole sweeps per second (two runs) | not measured | 9.4 and 9.5 |
| R3261B: the same with traces A and B both written | not measured | 5.7 |

So a trace read is five times as fast, and a live picture nearly twice: the analyser also needs time of its own for each
sweep, and the patch doesn't change that.

In narrow spans the analyser itself needs more time between two sweeps. A read that comes while it is busy with that has
to wait, and can then take up to 75 ms. That costs nothing: pause and read together stay the same.

For comparison: the author of EasyATE got 4.1 traces per second in full span from his R3361A with firmware F00.

## Status

* Runs in one R3261B (an R3261A changed to a B) since 26 December 2026. Tried on it, without problems: start-up,
  PRESET, CAL ALL, traces A and B, max hold, stopping a program in the middle of its reads, and answers with CR LF
  and with LF + EOI.
* Runs in one R3361B (an R3361A changed to a B) since 2 January 2027. So far only start-up and reading trace A have been
  tried on that one.
* On the R3261B, the patch did not change the calibration EEPROM: it was byte for byte the same before and after.
* The same code run from RAM gave traces that were byte for byte those of the original firmware.
* Longest test so far: the R3261B ran for about 5 hours with the live viewer reading traces, without any problem.
* The patched code was compared with the original in a 68000 emulator in 1115 cases: all five reply endings,
  traces A and B, text answers, slow listeners and aborted reads. There was no difference.
* **Only for firmware E20** (6 June 1994). The patcher refuses everything else.

## What you need

* The contents of your own chips labelled **SIS-E20-2592** and **SIS-E20-2593**. They are not included here: the
  firmware is Advantest's. Read them with an EPROM programmer.
* Two empty 27C010 EPROMs (128K x 8, 200 ns or faster)
* Python 3.8 or newer. The patcher needs nothing else
* For the GPIB scripts: `pyvisa` and a GPIB adapter. In principle, any adapter that PyVISA supports should work, as long
  as it shows up as `GPIB0`. Tested with an Agilent (now Keysight) 82357B USB-GPIB adapter on Windows

## Which version do I have?

`python r3261_turbo_ramtest.py check` tells you over GPIB, and changes nothing. It does this by comparing the
parts of the code that matter with E20.

## Procedure

1. Optional: try the fast code from RAM first, without opening the analyser.
   `python r3261_turbo_ramtest.py run`
   A power cycle removes it. The script saves a copy of your calibration EEPROM before it writes to RAM.
2. Read your two chips and make the new images:
   `python fast_tba_patch.py chip2592.bin chip2593.bin`
3. Burn them, and let the programmer verify them.
4. Switch the analyser off, pull the mains plug and replace **both** chips. Go by the labels. On the author's board,
   2592 is U100 and 2593 is U80 (see the photo below), but other boards can have other numbers. Mind pin 1.
5. Switch it on, and check:
   `python r3261_rom_check.py SIS-E20-2592_fastTBA.bin SIS-E20-2593_fastTBA.bin --time`
   It should say `SAME` and about 23 ms.

To undo it, put the original chips back.

![The four EPROMs on the board of an R3261B, with the two patched ones in place](docs/eproms.jpg)

*The author's R3261B. The patched EPROMs are the ones with the handwritten labels: U80 (2593) and U100 (2592). U85 (2591)
and U99 (2590) between them stay as they are. The two Xicor chips on the right are the calibration EEPROM: leave those
alone.*

> **Warning.** Use this at your own risk. Keep the original chips and a backup of the calibration EEPROM. That
> EEPROM has no write protection, so any program that goes astray in the analyser could damage it.

## Scripts

| Script | What it does |
| --- | --- |
| `fast_tba_patch.py` | Makes the two new EPROM images from your own E20 images. Works offline |
| `r3261_turbo_ramtest.py` | `check`: is this E20? `run`: tries the fast code from RAM (original E20 EPROMs only) |
| `r3261_rom_check.py` | Compares the EPROMs in the analyser with two images, and times the trace read. Only reads |
| `r3261_live.py` | Live picture of traces A and B, whichever are on. `bench` measures how many whole sweeps per second you get |

The GPIB address is 27 by default. `--an` changes it.

![The live viewer, showing 700 MHz to 1 GHz with max hold](docs/live.png)

*`r3261_live.py` on an R3261B: mobile networks between 700 MHz and 1 GHz. Yellow is the latest sweep, orange is the max
hold on the PC (the M key). It also catches transmitters that send in short bursts, which a single sweep often misses.*

## How it works

* **Conversion.** For each of the 701 points, the firmware divides by 8 with a general 32-bit division. The new code
  shifts instead: 5 ms instead of 64 (`src/trace_conversion.s`, at 0x59156).
* **Sending.** For each byte, the firmware called a routine that checks everything about the bus first. The new loop
  asks for "ready for the next byte" first, and only calls the old routine if that takes longer
  (`src/send_loop.s`, in unused space at 0x7A680). All GPIB answers use it, not just traces.
* E20 has no checksum over its EPROMs that we could find, and it starts without one being corrected.

**When you read traces in a loop, leave a pause between them** (about 80 ms with a 50 ms sweep and one trace, 125 ms with two). The analyser renews
the trace point by point while it draws its own screen, and it can't do that while it sends. Without a pause you get
over 40 pictures per second, but only one whole sweep.

## Credits

* **[EasyATE](https://github.com/ShadowStacker/Advantest-R3361A-EasyATE)**, Copyright (c) 2026 ShadowStacker, MIT licence. See the
  thank-you at the top. The code here was written anew for E20; no files of EasyATE are included.
* **macafeeje**, who found the undocumented memory commands `$RM` and `$WM`.
* Written with Claude (Anthropic).

Advantest is a trademark of its owner, who has nothing to do with this.

## License

BSD 2-Clause, see `LICENSE`. This covers the files here, not Advantest's firmware.
