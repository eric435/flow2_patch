# Fixing a firmware that this repo does not know

Use this page when `flow2.py identify` says `UNKNOWN`. Possible reasons:

- Lofree released a firmware update.
- You have a different Flow 2 model (for example the 68-key model) or a different Lofree keyboard.
- You have a different board revision.

**The ideas carry over. The addresses do not.** The bugs are in QMK's debounce and in one block of Lofree code in `matrix_task`. Other builds probably contain the same code, but at different addresses. `build.py` refuses an unknown firmware so that it cannot patch the wrong bytes.

A coding agent can do most of this work with you. Give it this repo and your dump, and tell it to read [AGENTS.md](../AGENTS.md).

## The procedure

### 1. Measure the problem first

Do not patch before you know the cause.

1. In VIA, check for tap-hold (dual-function) keys, especially on Space. They add lag by design.
2. Open [tools/keylog.html](../tools/keylog.html) in a Chromium browser. Do the key pair test and the typing lag test (see [TESTING.md](TESTING.md)). Save the results.
3. If possible, test with the keyboard connected directly to the computer, in wired mode.

### 2. Back up and look at the dump

```bash
python3 flow2.py backup
```

Check the output:

- The vector table must be valid: stack pointer `0x2000xxxx`, reset address odd (Thumb) and `0x0800xxxx`.
- "looks like" should show VIA raw HID and the QMK magic `0xDEADBEEF`. If it does not, the firmware may not be QMK. Then most of this repo does not apply.
- "code ends at": if the code goes past 64 KiB, the image size in your build script must change.

### 3. Disassemble

```bash
arm-none-eabi-objdump -D -b binary -m arm -M force-thumb --adjust-vma=0x08000000 firmware/stock/flow2_full.bin > firmware/stock/flow2.dis
```

Methods that worked (more in [research-log.md](research-log.md), section 4):

- **Find small helpers first.** `timer_elapsed` is "read the timer, subtract". List each call to it and the constant it is compared with. The debounce check is `cmp r0,#4` (DEBOUNCE − 1).
- **Compare with QMK source.** When a function matches `quantum/debounce/sym_defer_g.c` line by line, you know its arguments and globals.
- **Read the startup code.** The literal pool after the reset handler gives the `.data` and `.bss` ranges, so you know which RAM is used.
- **Use the USB descriptors.** The HID report descriptors show the firmware family, even with no strings.

### 4. Find the DFU path before you change anything

This is the most important step. Find and write down:

1. The `QK_BOOT` keycode (`0x7C00`) in the default keymap.
2. `reset_keyboard()` and `bootloader_jump()` (it writes `0xDEADBEEF` to the top of RAM).
3. The raw matrix array, and the row and column of two keys for a hatch (Esc and Left Shift on the known board).

Your patch must keep the normal DFU path working. If your patch replaces debounce, it must also add a hatch that reads the **raw** matrix, as [patch/eager_debounce.c](../patch/eager_debounce.c) does.

### 5. Find the patch locations

On the known firmware:

| What | How to recognise it | Known address |
|---|---|---|
| Replay block | In `matrix_task`: `ldrb r1,[r3]; cbz r1, X; cbz r2, X; movs r2,#24; movs r1,#0; add r0,sp,#40` (bytes `19 78 91 b3 8a b3 18 22 00 21 0a a8`). Patch the first `cbz` to `b.n X` | `0x08006A82` |
| Debounce call | The only `bl` to QMK `sym_defer_g`. That function has `cmp r0,#4` after a `timer_elapsed` call | `0x080071BA` → `0x080071D8` |
| Column delay | `movs r0,#144; b.w delay_cycles` (`90 20` then a `b.w`) | `0x08006FFE` |
| `timer_read32` | Returns the system tick in ms | `0x08009254` |
| `reset_keyboard` | Leads to `bootloader_jump` | `0x08005554` |
| ChibiOS heap pointer | `ch_memcore.basemem`. The heap only grows up | `0x200045A8` |
| Free RAM for patch state | Top of the heap, below the bootloader magic | `0x20006E00` |
| Free flash for patch code | Zeros after the end of the code | `0x0800F300` |

Search for the byte patterns first. A unique match is strong evidence. More than one match, or none, needs a careful look.

### 6. Make a port

Do not edit the files for the known firmware. Copy them:

```bash
mkdir -p ports/<first 8 hex digits of your stock hash>
cp build.py ports/<hash8>/build.py
cp -r patch ports/<hash8>/patch
```

In the copy:

1. Set `STOCK_64K_SHA256` to your stock hash.
2. Change every address constant. Change the addresses at the top of `eager_debounce.c` and in `patch.ld`.
3. **Keep all the checks.** The script must refuse a wrong input hash, wrong bytes at a patch location, a non-empty target area, and any change outside the intended ranges.
4. The copy uses its own `patch/` folder. Set `OUT_DIR` and `DEFAULT_STOCK` to the repo's `firmware/` folder (`HERE.parent.parent / "firmware" / ...`).

### 7. Test in the emulator

The emulators in `tools/` run the real firmware code. Their addresses are constants at the top of each file. Copy them into your port folder and change the constants. Then:

- `emulate_debounce.py`: press counts, latency, and the hatch (it must fire after 2 s, and must not fire for Esc alone).
- `emulate_keypipeline.py`: the USB reports for two keys pressed in one scan.
- `audit_memory.py`: every memory access of the patch stays in its allowed areas.

Setup: `python3 -m venv .venv && .venv/bin/pip install -r tools/requirements.txt`.

### 8. Flash in stages

After each stage, check the DFU path (Fn + Left Shift + Esc) before you go to the next stage.

| Stage | Image | Proves |
|---|---|---|
| 0 | Your stock code (`flow2.py restore`) | Write and readback work |
| 1 | Stock with a one-byte change, for example DEBOUNCE 5 → 8 ms | The patch → write → boot cycle works |
| 2 | The full patch, with the hatch | The fix. Test the hatch too |

Use `flow2.py flash` for each stage. It shows the changed ranges. Check that they are only the ones you expect.

### 9. Share

Open a pull request with:

- Your keyboard model and the stock hash (first 64 KiB).
- Your `ports/<hash8>/` folder.
- Your keylog results before and after.
- Add both hashes to `KNOWN` in `flow2.py`.

**Do not include firmware files.** Each person dumps their own.
