# Lofree Flow 2 firmware fixes

Binary patches for the **Lofree Flow 2** keyboard's stock firmware, which fix doubled letters and uneven typing latency. The patch is applied to *your own* firmware dump and flashed with the chip's ROM bootloader, so you can always go back to stock.

> Not affiliated with Lofree. You use this at your own risk. No vendor firmware is in this repo: you dump your own.

## What it fixes

| Problem | Cause | Fix |
|---|---|---|
| **First letter typed twice** when two neighbouring keys (same matrix row) are pressed together: `iio`, `gghh`, `//` | Lofree code in `matrix_task` re-presses the previous key when two keys in one row go down in the same scan. QMK then sends `[I] [ ] [I] [I,O]` | Skip that block (one instruction) |
| **Uneven key latency**: presses 5–17 ms late, worse in fast rolls | QMK `sym_defer_g` debounce: one 5 ms timer for the whole keyboard that restarts on every key change | Per-key debounce: a press is sent after 2 scans (~0.5–1 ms), a release after 5 ms open |
| **Phantom/one-scan misreads** | The column is released for only 2 µs before the next column is read | 30 µs (QMK's default) |

Measured on the keyboard with [tools/keylog.html](tools/keylog.html): i+o pressed together doubled the `i` in **13 of 36 tries** before the replay fix and **0** after. Emulator numbers are in [docs/TESTING.md](docs/TESTING.md).

**Not a firmware bug, but worth knowing:** a dual-function (tap-hold) Space set in VIA delays every space until you release it, and during a roll the space arrives together with the next letter. If typing feels laggy, check VIA first.

## Quick start (macOS; Linux works the same)

You need `wb32-dfu-updater_cli`, the `arm-none-eabi` GCC toolchain and Python 3. See [docs/FLASHING.md](docs/FLASHING.md) for the full procedure, the safety notes and how to go back to stock.

```bash
# 1. Keyboard in wired mode, then enter DFU: Fn + Left Shift + Esc
wb32-dfu-updater_cli --list

# 2. Back up your stock firmware (do it twice and compare)
wb32-dfu-updater_cli --upload firmware/stock/flow2_full.bin --upload-size 262144

# 3. Build the patched image (refuses anything but the known stock firmware)
python3 build.py --stock firmware/stock/flow2_full.bin

# 4. Flash, read back, compare hashes, restart
wb32-dfu-updater_cli --dfuse-address 0x08000000 --download firmware/builds/flow2_patched_r5_l5_d2160.bin
wb32-dfu-updater_cli --upload readback.bin --upload-size 65536 && shasum -a 256 readback.bin
wb32-dfu-updater_cli --reset
```

The default build's SHA-256 is `f17936a1fc83a016aaa6294eb7e20290a45096f6e46c9203b5b68e882936c37a`. Your readback must match it.

⚠️ **Never use `wb32-dfu-updater_cli -t` (toolbox mode).** It is likely to erase the whole flash.

## Known firmware version

`build.py` only patches this firmware, identified by the SHA-256 of the **first 64 KiB** of the dump (all the code):

`3075b0fa60066ea0000c27b828c2796d2cba8600e3efd90039ab4c50c81e39e9`

The rest of a full dump can hold your VIA settings, so its hash varies from keyboard to keyboard and isn't checked. Tested on the full-size (100-key) Flow 2 with this firmware. A different firmware version or board variant means every address must be checked again (see below).

USB `388d:0027`, WB32FQ95 MCU, QMK + ChibiOS with the identifying strings removed.

### Other Flow 2 variants and firmware versions

The **ideas** carry over to any Flow 2 build, because they're QMK's debounce and one Lofree block in `matrix_task`. The **addresses** don't. A different layout (Windows/Mac keycaps on the same board are likely the same firmware), size (68 keys vs 100 keys), or firmware update compiles to different addresses. `build.py` refuses anything whose first 64 KiB doesn't match, so it can't patch the wrong code by accident.

To port it, find these in a disassembly of your dump (`arm-none-eabi-objdump -D -b binary -m arm -M force-thumb --adjust-vma=0x08000000`) and update `build.py` and the addresses at the top of `patch/eager_debounce.c`:

| What | How to recognise it |
|---|---|
| Replay block | In `matrix_task`: `ldrb r1,[r3]; cbz r1, X; cbz r2, X; movs r2,#24; movs r1,#0; add r0,sp,#40` (bytes `19 78 91 b3 8a b3 18 22 00 21 0a a8` here). Patch the first `cbz` to `b.n X` |
| Debounce call | The only `bl` to QMK `sym_defer_g`, the function with `cmp r0,#4` (DEBOUNCE − 1) after a `timer_elapsed` call |
| Column delay | `movs r0,#144; b.w delay_cycles` (`90 20` then a `b.w`) |
| Patch needs | `timer_read32`, `reset_keyboard`, the raw/cooked matrix arrays, the ChibiOS heap pointer, free RAM at the top of the heap, Esc/LShift matrix positions, matrix size |

The emulators in `tools/` use the same addresses. Run them on your build before flashing.

## Layout

| Path | What |
|---|---|
| `build.py` | Stock dump → patched image, with every byte checked |
| `patch/` | The replacement debounce in C, plus its linker script |
| `tools/keylog.html` | Browser key-timing logger: doubled-key test and typing-lag test |
| `tools/emulate_*.py`, `tools/audit_memory.py` | Run the real firmware code in an ARM emulator (Unicorn) |
| `docs/FIRMWARE.md` | What matters in the firmware: memory map, key functions, the bugs |
| `docs/FLASHING.md` | Dump, build, flash, verify, go back to stock |
| `docs/TESTING.md` | How each fix was measured, and the results |
| `docs/research-log.md` | The full working notes, for the details |
| `firmware/` | Your dumps and builds (git-ignored) |

Build options: `--release-ms`, `--lockout-ms`, `--delay-cycles`, and `--keep-replay` (A/B testing only). Run `python3 build.py -h` for the list.

## License

MIT, see [LICENSE](LICENSE). It covers the scripts, patch source and docs here, not Lofree's firmware.
