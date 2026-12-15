# Lofree Flow 2 firmware fixes

This repo helps you fix the **Lofree Flow 2** keyboard's stock firmware. It fixes doubled letters and uneven typing lag.

You do not download firmware from here. You read the firmware from **your own** keyboard, patch that file, and write it back. You can always write your original firmware back.

> Not affiliated with Lofree. You use this at your own risk. This repo contains no vendor firmware.

## What it fixes

| Problem | Cause | Fix |
|---|---|---|
| **The first letter types twice** when you press two keys in the same row together: `iio`, `gghh`, `//` | Lofree code in `matrix_task` presses the previous key again when two keys in one row go down in the same scan | Skip that code (one instruction) |
| **Uneven key lag**: presses arrive 5–17 ms late, more in fast rolls | QMK `sym_defer_g` debounce: one 5 ms timer for the whole keyboard. Each key change restarts it | Debounce per key: a press is sent after 2 scans (~0.5–1 ms), a release after 5 ms |
| **Phantom keys from one-scan misreads** | The firmware waits only 2 µs after each column before it reads the next | Wait 30 µs (the QMK default) |

Measured on the keyboard with [tools/keylog.html](tools/keylog.html): i+o pressed together doubled the `i` in **13 of 36 tries** before the fix, and **0** after. Emulator results are in [docs/TESTING.md](docs/TESTING.md).

**Check this first.** A tap-hold (dual-function) Space in VIA delays every space until you release the key. This feels like lag, but it is not a firmware problem. Set Space to a plain `KC_SPC` in VIA and test again.

## Is it safe?

The keyboard's chip (WB32FQ95) has its update program (the DFU bootloader) in read-only memory. A bad firmware image cannot erase it. The real risk is a firmware that **cannot get back into DFU mode**, because the normal way in (Fn + Left Shift + Esc) runs through the firmware. The tools here reduce that risk:

- `build.py` patches **only** the one known stock firmware. It checks every byte it changes. It refuses all other input.
- `flow2.py` reads back every write and compares the hash. It restarts the keyboard **only** if the hash matches.
- The patch adds a second way into DFU mode: **hold Esc + Left Shift for 2 seconds**. This works even if the keymap or debounce breaks.
- You keep a backup of your stock firmware. `flow2.py restore` writes it back.

⚠️ **Never use `wb32-dfu-updater_cli -t` (toolbox mode).** It can erase the whole flash. No step in this repo uses it.

## Choose your path

First, back up your firmware and identify it (steps 1–3 below). Then:

- **`flow2.py identify` says `KNOWN: STOCK`.** Your firmware is the one this repo was made for. Follow the [Quick start](#quick-start).
- **It says `UNKNOWN`.** You have a different firmware version or a different Flow 2 model. **Do not** flash the build from this repo. The fixes probably still apply, but the addresses are different. Read [docs/PORTING.md](docs/PORTING.md), or let a coding agent do the work (next section).

## Fix it with a coding agent

This repo is written so that a coding agent (Claude Code, Codex, Cursor and similar) can help you. [AGENTS.md](AGENTS.md) tells the agent the safety rules and the procedure.

1. Clone this repo.
2. Do steps 1–3 of the Quick start (install the tools, back up, identify). Your dump is now in `firmware/stock/flow2_full.bin`.
3. Open the agent in the repo folder and give it this prompt:

   > Read AGENTS.md. My Lofree Flow 2 firmware dump is at `firmware/stock/flow2_full.bin`. My problem is: *(describe what goes wrong when you type)*. Help me find the cause and fix it. Do not write anything to the keyboard without asking me first.

The agent cannot press keys on your keyboard. It will ask you to put the keyboard in DFU mode, to type tests, and to confirm each write.

## Quick start

For macOS. Linux uses the same commands; install the tools with your package manager.

**1. Install the tools.**

```bash
brew install wb32-dfu-updater_cli
```

```bash
brew install --cask gcc-arm-embedded
```

You also need Python 3. In VIA, save your layout (*Save + Load → Save*). Flashing can reset it.

**2. Back up your firmware.** Set the mode switch to wired. Connect the keyboard directly to the computer (no hub, no KVM). Press **Fn + Left Shift + Esc**. The keyboard stops typing: it is now in DFU mode.

```bash
python3 flow2.py backup
```

This reads the flash two times and compares the two files. Copy `firmware/stock/flow2_full.bin` to a safe place that is not this computer.

**3. Identify the firmware.** `backup` does this for you. To do it again:

```bash
python3 flow2.py identify firmware/stock/flow2_full.bin
```

Continue only if it says `KNOWN: STOCK`.

**4. Recommended: write your stock firmware back once.** This proves that writing and reading back work on your computer, with no change to the keyboard. Keep the keyboard in DFU mode.

```bash
python3 flow2.py restore --stock firmware/stock/flow2_full.bin
```

**5. Build the patched image.**

```bash
python3 build.py --stock firmware/stock/flow2_full.bin
```

The SHA-256 of the default build is `f17936a1fc83a016aaa6294eb7e20290a45096f6e46c9203b5b68e882936c37a`. If your hash is different, stop and open an issue.

**6. Flash it.** Put the keyboard in DFU mode again (Fn + Left Shift + Esc).

```bash
python3 flow2.py flash firmware/builds/flow2_patched_r5_l5_d2160.bin --stock firmware/stock/flow2_full.bin
```

The script shows every changed byte range and asks you to type `flash`. After the write it reads the flash back. It restarts the keyboard only if the readback matches.

**7. Test it.**

1. Type on every key, including the right-hand columns and the bottom row.
2. Press **Fn + Left Shift + Esc**. Run `wb32-dfu-updater_cli --list`: it must find the keyboard. Run `wb32-dfu-updater_cli --reset`.
3. Hold **Esc + Left Shift for 2 seconds**. Do the same check.

**To go back to stock:** enter DFU mode, then run `python3 flow2.py restore --stock firmware/stock/flow2_full.bin`.

More detail and the manual commands: [docs/FLASHING.md](docs/FLASHING.md).

## Known firmware

`build.py` and `flow2.py` identify firmware by the SHA-256 of the **first 64 KiB** of the dump. All the code is in that part. The rest of the flash can hold your VIA settings, so the hash of the full dump is different on each keyboard.

| SHA-256 of the first 64 KiB | What |
|---|---|
| `3075b0fa60066ea0000c27b828c2796d2cba8600e3efd90039ab4c50c81e39e9` | Stock firmware, full-size (100-key) Flow 2. USB `388d:0027` |
| `f17936a1fc83a016aaa6294eb7e20290a45096f6e46c9203b5b68e882936c37a` | This repo's default patched build of that firmware |

**Did you fix another version?** Open a pull request with the stock hash, the keyboard model, and your patch. Do not include the firmware file.

## Files

| Path | What |
|---|---|
| `flow2.py` | Back up, identify, flash and restore, with all the safety checks |
| `build.py` | Your stock dump → patched image. Checks every byte |
| `AGENTS.md` | Instructions for a coding agent that helps you |
| `patch/` | The new debounce code in C, and its linker script |
| `tools/keylog.html` | Key-timing test in the browser: doubled keys and typing lag |
| `tools/emulate_*.py`, `tools/audit_memory.py` | Run the real firmware code in an ARM emulator (Unicorn) |
| `docs/FLASHING.md` | Back up, build, flash, check, go back to stock. Recovery |
| `docs/PORTING.md` | How to fix a firmware that this repo does not know |
| `docs/FIRMWARE.md` | The important parts of the firmware: memory map, functions, bugs |
| `docs/TESTING.md` | How each fix was measured, and the results |
| `docs/research-log.md` | The full working notes |
| `firmware/` | Your dumps and builds (git ignores them) |

Build options: `--release-ms`, `--lockout-ms`, `--delay-cycles`, and `--keep-replay` (for A/B tests only). Run `python3 build.py -h`.

## License

MIT, see [LICENSE](LICENSE). It covers the scripts, patch source and docs in this repo. It does not cover Lofree's firmware.
