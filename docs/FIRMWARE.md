# What matters in the Flow 2 firmware

The highlights. The full working notes are in [research-log.md](research-log.md).

## Hardware

| | |
|---|---|
| MCU | Westberry **WB32FQ95** (Cortex-M3, 72 MHz: 12 MHz crystal × 12 ÷ 2). The ROM bootloader (v0.4, chip ID `0x3A50E980`) reports 256 KiB flash / 36 KiB RAM. The firmware is linked as 128 KiB / 28 KiB |
| Bootloader | **Mask ROM** at `0x1FFFE000`. Flash writes can't touch it, so the board can't be bricked by a bad image as long as you can still get into DFU |
| USB | `388d:0027`, full speed, all interrupt endpoints `bInterval = 1` (1 ms polling) |
| Matrix | 6 rows × 18 columns, QMK `col2row`, each row stored as a `uint32_t` |
| Radio | A separate chip on UART1/UART3. Its firmware isn't in the dump |
| Volume slider | A separate touch chip on a 9600-baud UART |

## Firmware

**QMK + ChibiOS**, with the identifying strings removed. VIA raw HID on usage page `0xFF60`/`0x61`, QMK report IDs, `QK_BOOT = 0x7C00`. All code and data sit below `0x0800F22C`, and the rest of the first 64 KiB is zero (the patch goes in at `0x0800F300`).

### Addresses worth knowing

| Address | What |
|---|---|
| `0x080000E0` | Reset handler: `.data` copied from `0x0800EC4C` → `0x20000C00–0x200011D4`, `.bss` up to `0x200049EC` |
| `0x08006BB8` | `keyboard_task` |
| `0x080069F8` | `matrix_task`: walks rows/columns, calls `action_exec` for each change. **Contains the replay block** (below) |
| `0x080071BA` → `0x080071D8` | The only call to `debounce()` (QMK `sym_defer_g`, `DEBOUNCE` check `cmp r0,#4` at `0x08007210`) |
| `0x08006FFE` | `matrix_output_unselect_delay()`: `movs r0,#144; b.w delay_cycles` (2 µs) |
| `0x08005764` | `action_exec` |
| `0x08007DD0` | `dynamic_keymap_get_keycode`: VIA keymap in emulated EEPROM |
| `0x0800E130` | Default keymap in flash: 6×18 `uint16` per layer (216 bytes) |
| `0x080099D0` | Wired USB send. `host_driver` pointer at `0x200035FC` → `0x20000CE8` |
| `0x08009254` | `timer_read32` |
| `0x08005554` → `0x080092F0` | `reset_keyboard` → `bootloader_jump` (writes `0xDEADBEEF` to `0x20006FFC`) |
| `0x200049F0`–`0x20007000` | ChibiOS core heap. Only grows upwards; its pointer is at `0x200045A8` |

### How Fn + LShift + Esc gets to DFU

Layer 4 holds `QK_BOOT` at the Esc position → `reset_keyboard()` → `bootloader_jump()` sets the magic value and resets → early boot jumps to ROM DFU. This path goes **through debounce**, so the patch adds a second way in that doesn't depend on it: **Esc + Left Shift held for 2 s**, read from the raw matrix.

## The three fixes

### 1. Replay of the previous key (the doubled first letter)

In `matrix_task`, before each key-down event, Lofree added a check (`0x08006A7E`–`0x08006AB2`): if the last event was a press, the matrix was empty in the previous scan, and this is a different key, it calls `action_exec()` **again for the previous key** (`0x08006AE6`). QMK's `register_code()` sees a key that's already held and does release → send → press → send. The computer gets `[I] [ ] [I] [I,O]`.

`matrix_previous` is updated after each row, so this only happens for **two keys in the same row** that land in the **same scan**. The key in the lower column doubles. Stock's whole-keyboard debounce releases changes in batches, which makes "same scan" very common.

Fix: `0x08006A82` `cbz r1` → `b.n 0x08006AEA` (`91 b3` → `32 e0`). The bookkeeping after the block still runs.

What the block was for is unknown. Perhaps it worked around the radio losing a key press on wake, but it runs in every mode.

### 2. Debounce

Stock `sym_defer_g` reports nothing until the *whole keyboard* has been quiet for 5 ms, and any key change restarts the wait. A key late in a fast roll waited for the ones before it: up to 17 ms in the emulator.

The replacement ([patch/eager_debounce.c](../patch/eager_debounce.c), 420 bytes at `0x0800F300`):
- **Press:** sent once the key reads down on 2 consecutive scans, then ignored for 5 ms (press bounce).
- **Release:** sent after the key has read open for 5 ms, per key.
- **State:** 256 bytes at the top of the ChibiOS heap (`0x20006E00`). If the heap ever grows into it, the patch hands back to the stock debounce.
- **Hatch:** Esc + LShift held 2 s on the raw matrix → DFU.

### 3. Column-release delay

After each column the firmware waited only 144 cycles (2 µs) before reading the next one. The column line floats back up through a weak pull-up, so a key held on one column could show up for a scan on the next. The delay now goes through a 4-instruction stub that waits 2160 cycles (30 µs, QMK's default), which adds about 0.5 ms per full scan.

## Not fixed (found while looking)

- **Wireless dropping key reports** (`0x0800CF9C`): the radio send drops a report if a "radio asleep" timestamp is more than 1 s old. A dropped release means a stuck, auto-repeating key.
- **Radio TX queue** (`0x0800DCD8`): when full it drops packets silently, and no caller checks.
- **Wired USB send:** 100 ms timeout, after which queued reports are discarded. Only happens if the host stops reading the endpoint.
- **Backlight idle timeout:** 10 s (`movw r3,#10000` at `0x08004036`).
- **Volume slider:** the parser is at `0x08002F80` and the step function at `0x08004D98`, which sends VOLU/VOLD with `tap_code`. A good place to hook remapping.
- **Chip check** at `0x0800EB58` runs before every radio packet and hangs (`b .`) unless the chip ID matches. Leave it alone.
