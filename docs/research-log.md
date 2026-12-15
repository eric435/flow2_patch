> **Working notes, kept as written while the work was done (December 2026).** File names and paths refer to an earlier layout: `stage2b/`, `make_stage2c.py` and the `flow2_stage*` images are now all `build.py`. "DeskHop" is the KVM switch the keyboard was first tested through. For the short version, see [FIRMWARE.md](FIRMWARE.md).

# Lofree Flow 2 – what we learned (December 2026)

How to flash each stage, with the commands and hashes: [FLASHING.md](FLASHING.md).

---

## TL;DR

- The Flow 2's typing problems were caused by **QMK's default debounce (`sym_defer_g`, 5 ms)**:
  - **Uneven lag:** one timer for the whole keyboard, which every key change restarts. In a fast roll the first key arrived 17 ms late.
  - **Double letters:** a contact that dropped out for 5 ms or more while held counted as a new press.
- We **replaced that one function** in the stock firmware with a debounce that reports presses immediately and filters releases per key. Nothing else changed, so wireless, VIA, the mode slider and the DFU combo all still work.
- It's flashed and working. Stock can be restored at any time with the same tool.

---

## 1. The hardware

| Thing | Value |
|---|---|
| MCU | Westberry **WB32FQ95** (Cortex-M3). Firmware is linked as the **xB** variant: 128 KiB flash, 28 KiB RAM |
| USB VID:PID | `388d:0027` |
| Matrix | 6 rows × 18 columns (rows stored as `uint32_t`) |
| Mode slider | Pins PB9 + PC14 (wired / BT / 2.4 GHz), checked every 50 ms |
| Radio | A separate chip on UART1/UART3. Its firmware isn't in our dump |
| Bootloader | In **mask ROM** at `0x1FFFE000`. Writes to flash can't touch it |

## 2. The firmware

It's **QMK + ChibiOS** with the identifying strings stripped. Signs:
- Raw HID on usage page `0xFF60` / usage `0x61` (VIA)
- QMK's report IDs on the shared endpoint (2 mouse, 3 system, 4 consumer, 6 NKRO)
- The `QK_BOOT` keycode `0x7C00`
- QMK's `bootloader_jump`, which uses the value `0xDEADBEEF`

### Memory map (stock)

| Address | What |
|---|---|
| `0x08000000` | Vector table (stack top `0x20000400`, reset `0x080001B9`) |
| `0x08000000–0x0800F22C` | All code + the start-up data. **Everything above is zero** |
| `0x080071D8` | `debounce()`: QMK `sym_defer_g`. Its only caller is at `0x080071BA` |
| `0x08007210` | `cmp r0, #4`, the `DEBOUNCE = 5` check |
| `0x08009254` / `0x080091BE` | `timer_read32` / `timer_elapsed32` |
| `0x08005554` | `reset_keyboard()`, which calls `bootloader_jump()` at `0x080092F0` |
| `0x08009304` | Early boot: if the RAM value is `0xDEADBEEF`, jump to the ROM bootloader |
| `0x0800E130` (file) | Keymap: 6×18 × `uint16`, 216 bytes per layer |
| RAM `0x20000000–0x0C00` | Main and process stacks |
| RAM `0x20000C00–0x200049EC` | `.data` + `.bss` |
| RAM `0x200049F0–0x20007000` | ChibiOS core heap. **Grows upwards only, never frees.** Its position is stored at `0x200045A8` |
| RAM `0x20006FFC` | The `0xDEADBEEF` "go to bootloader" value |

### How Fn + LShift + Esc reaches DFU
```
Fn+LShift → layer 4 → Esc position holds QK_BOOT (0x7C00)
  → reset_keyboard() → bootloader_jump(): write 0xDEADBEEF to 0x20006FFC, reset
  → early boot sees the value → jump to ROM DFU at 0x1FFFE000
```
**Important:** this path goes *through debounce*, so a broken debounce would break the combo too. That's why stage 2 adds a backup combo that works from the raw matrix.

## 3. Tools

| Tool | Use |
|---|---|
| `wb32-dfu-updater_cli` (Homebrew) | Reading and writing flash over DFU |
| `arm-none-eabi-objdump` | Disassembling: `-D -b binary -m arm -M force-thumb --adjust-vma=0x08000000` |
| `arm-none-eabi-gcc` | Compiling the patch freestanding for Cortex-M3 |
| `unicorn` (Python, in a venv) | Running the real firmware code in an emulator |
| QMK's `ChibiOS-Contrib` on GitHub | WB32 register map (`wb32fq95xx.h`) and linker scripts |

### DFU commands that worked
```bash
wb32-dfu-updater_cli --list
wb32-dfu-updater_cli --upload out.bin --upload-size 65536
wb32-dfu-updater_cli --dfuse-address 0x08000000 --download image.bin
wb32-dfu-updater_cli --reset
```
⚠️ **Never use `-t` / `--toolbox-mode`.** It "disables read protection", which on these chips usually means **erasing all of flash**.

## 4. Lessons learned

### Dumping
- **Use binary sizes.** `--upload-size 256000` silently cut off the last 6 KiB. The right value is 262144 (256 KiB); for the code area alone, 65536 is enough.
- **Dump twice and compare hashes** before trusting a backup.
- **Quick checks on a dump:** a valid vector table at the start (stack top `0x2000xxxx`, odd Thumb addresses), plus a randomness map in 4 KiB blocks. Code scores about 6.7–6.9 bits per byte, empty flash scores 0.
- Our dump came out readable, so read protection was off.

### Reverse engineering without symbols
- **Find the tiny helpers first.** `timer_elapsed` is just "read the timer, subtract". Listing every call to it along with the number it's compared to turned up the debounce (`cmp #4`), the 50 ms slider poll, the 500 ms timers, and so on.
- **Compare against QMK source.** Once a function's shape matched `sym_defer_g.c` line for line, the meaning of the arguments, the globals and the return value were known.
- **Read the start-up code** to map RAM: stack, `.data` and `.bss` ranges come straight from the literal pools at `0x0800017C–0x080001A4`.
- **USB descriptors give the game away:** HID report descriptors and usage pages identify the firmware family even with every string removed.

### Patching safely
- **The ROM bootloader is what makes this safe.** Flash writes can't brick the chip, but they *can* break the way into DFU, so protect that path.
- **Flash in stages:**
  0. Your own stock image, to prove writing and reading back work.
  1. A one-byte change, to prove the patch → flash → boot cycle.
  2. The real change.
- **Always read back after writing** and compare hashes. The tool may not check what it wrote.
- **Write only what you need** (the first 64 KiB), never zeros over areas you don't understand.
- **Make the build scripts refuse anything unexpected:** wrong input hash, a non-empty target area, wrong bytes at the call site, any change outside the expected areas.
- **Freestanding patch rules:**
  - No `.data` or `.bss`, because start-up code won't set them up.
  - No external symbols.
  - Firmware functions are called by fixed address, with the Thumb bit set (`0x08009255`, …).
  - Use `-fno-tree-loop-distribute-patterns`, or GCC can turn your clearing loop into a call to `memset`, which doesn't exist here.
- **Borrowed RAM isn't zeroed at boot.** Check a marker value, and re-initialise if the timer went backwards (which means a reboot).
- **Borrow RAM only where the code proves it's free.** ChibiOS' core allocator only grows upwards, so the top of the heap is safe. The patch re-checks the heap position on every call and falls back to the stock debounce if the heap ever gets close.

### Testing in the emulator
- **Run the *real* compiled code** in an emulator, with the firmware's helpers swapped for Python versions. That gave real numbers, not guesses.
- **It corrected a wrong assumption:** a 1 ms blip can't cause a double press under defer debounce. Real chatter is a *held* key dropping out for at least the debounce time.
- **Log every memory access** while random keys are mashed, to prove the patch stays inside its allowed areas.
- **Test the negative cases too:** the hatch must *not* fire for Esc alone, or for a 1.5 s hold.

## 5. Results (emulator, 0.5 ms scan)

| Scenario | Stock (5 ms) | Stage 1 (8 ms) | **Stage 2 (eager/defer per key)** |
|---|---|---|---|
| Press delay | 5 ms | 8 ms | **0 ms** |
| 5-key roll, 3 ms apart | 17/14/11/8/5 ms | 20/17/14/11/8 ms | **0/0/0/0/0 ms** |
| Held key drops out for 6 ms | double | single | **single** |
| Held key drops out for 10 ms | double | double | double (failing switch) |
| Real double tap 15 ms apart | 2 | 2 | 2 |
| 3 ms glitch | ignored | ignored | registers (eager trade-off) |

## 6. What's on the keyboard now

`flow2_stage2_eager_r8_l5_64k.bin` (SHA-256 `b3931beb…c583`):
- **Code:** 376 bytes at `0x0800F300`, with the call at `0x080071BA` redirected to it
- **Press:** reported on the first scan that sees it, then that key ignores its contacts for 5 ms
- **Release:** reported after the key has been open for 8 ms in a row (per key)
- **State:** 256 bytes at `0x20006E00`
- **Safety hatch:** hold **Esc + Left Shift for 2 s** → DFU, checked on the raw matrix. Confirmed working on the keyboard.

To change the release window: `python3 stage2/make_stage2.py --release-ms N`, then flash as in FLASHING.md.

## 7. Open questions

- **Where VIA keymap changes are stored.** They aren't in the first 64 KiB.
- **What the 0x10000–0x40000 region is.** It reads as all zeros: either erased flash, or flash that doesn't exist (the chip may be the 128 KiB xB).
- **A second route into `reset_keyboard()`** near `0x08003B1C`, tied to the slider pins and a 500 ms timer. Possibly a factory way into DFU.
- **Whether the patch helps in wireless modes.** It should, since debounce runs before the USB/radio split, but this hasn't been tested.
- **Typing through DeskHop.** If lag feels uneven again, check DeskHop next.

## 8. Files here

| File | What |
|---|---|
| `flow2_full_a.bin`, `_b.bin` | Full stock dumps. **Keep a private backup; don't commit (vendor firmware)** |
| `flow2_stage0_stock_64k.bin` | Stock, first 64 KiB (the restore image) |
| `flow2_stage1_debounce8_64k.bin` | Stock with DEBOUNCE set to 8 ms |
| `flow2_stage2_eager_r8_l5_64k.bin` | Stage 2 image |
| `make_stage1.py` | Builds the stage 0 and stage 1 images |
| `stage2/` | `eager_debounce.c`, `patch.ld`, `make_stage2.py` |
| `emulate_debounce.py` | Emulator test rig (needs `pip install unicorn`) |
| `stage2b/` | Stage 2b: `eager_debounce.c` (+ delay stub), `patch.ld`, `make_stage2b.py` |
| `flow2_stage2b_eager_r8_l5_c2_d2160_64k.bin` | Stage 2b image (§11). On the keyboard as of 2026-12-14 (readback matched) |
| `flow2_stage2b_eager_r5_l5_c2_d2160_64k.bin` | Stage 2b with a 5 ms release window (base of 2c) |
| `flow2_stage2c_eager_r5_l5_c2_d2160_noreplay_64k.bin`, `make_stage2c.py` | 5 ms 2b + the "replay last key" block switched off (§12) |
| `emulate_keypipeline.py`, `emulate_keypipeline_results.txt` | Runs the real matrix_task → action_exec → USB report path and prints every report (§12) |
| `keylog.html` | Browser key-timing logger: groups tries, flags any key pressed twice in one try |
| `audit_memory.py` | Memory-access audit of the patch in the emulator |
| `emulate_stage*_results.txt` | Emulator output |
| `FLASHING.md` | Step-by-step flashing with hashes |

---

## 9. Main loop and stall analysis (stock firmware)

The main loop (`main()` at `0x08007244`) runs these in turn:

| Call | What |
|---|---|
| `0x08009AAC` | QMK `protocol_pre_task` |
| `0x08007240` → `0x08006BB8` | QMK `keyboard_task` (matrix scan → debounce → keymap → report) |
| `0x08009AB0` | QMK `protocol_post_task` |
| `0x08009A24` | QMK `housekeeping_task` |
| `0x08007D94` | Small helper |
| `0x0800697E` | **Lofree task:** mode handling (`0x08002474`) + slider/500 ms check (`0x08003B1C`) |

**Mode byte `0x20000C78`:** 1 = wired, 2 = wireless. `set_mode()` at `0x0800252C` switches QMK's host driver:

| Mode | Host driver | What else happens |
|---|---|---|
| Wired | `0x20000CE8`: QMK USB. `send_report()` at `0x080099D0` | USB restarted via `restart_usb_driver()` at `0x08009944`, which sleeps **50 ms** |
| Wireless | `0x20000C64`: radio. `send_keyboard` at `0x08002120` → `0x0800CF9C` | USB stopped; PB1 changed (probably radio power/wake) |

**Everything that can stall the main loop:**

| What | When | Effect |
|---|---|---|
| `usb_endpoint_in_send()` at `0x08009E90`, called with a 100 ms timeout | Wired, when the host stops reading an endpoint and its small queue fills | **Up to 100 ms with no key scanning**, then the queued reports are **thrown away**, and later reports are dropped until the host reads again. Dropped releases → stuck key → the computer's key repeat can turn it into a double letter |
| `suspend_power_down()` at `0x080091E8`: `wait_ms(17)` per loop | Wired, only after `USBD1.state == USB_SUSPENDED` (5) for 3 s and PC15 is high | Only while the computer has suspended USB, not during typing |
| `restart_usb_driver()`: 50 ms | Mode changes / USB re-initialisation | One-off |
| `reset_keyboard()`: 250 ms | DFU entry only | — |
| Nothing else | QMK `keyboard_task`, housekeeping, slider poll (50 ms timer, no sleep) | No other blocking found in the wired path |

**Conclusion:** the stock loop is clean for wired typing *as long as the host reads every endpoint promptly*. A computer plugged in directly does that every 1 ms. **A USB host that pauses reading** (for example DeskHop's RP2040 host stack while it's busy) triggers exactly the stall → burst → dropped-report pattern. Next test: Flow 2 straight into the Mac vs through DeskHop.

## 10. Radio link (first findings)

- **Packet format:** payload (≤ 67 bytes) + **1-byte checksum** = sum of the bytes mod 256 (`0x0800CF3C` + `0x0800CF22`).
- **Keyboard report:** `A1` + the 8-byte boot report. `0xA1` is the Bluetooth HID "input data" header, so the radio module seems to take near-raw Bluetooth-HID frames.
- **NKRO:** a separate builder at `0x0800D01C` (up to 30 bytes of key bitmap).
- **17 places** build radio packets (the callers of `0x0800CF3C`). These are the message types still to be decoded.
- **Single transmit choke point:** `0x0800DCD8` puts every outgoing packet into a TX queue (≤ 50 bytes each, ring at `0x2000437C`). It doesn't block; if the queue is full it returns 0 and the packet is dropped. A separate task sends the queue out over UART1 (`0x40003800`) or UART3 (`0x40008400`). Baud rate not yet found.
- **Every 1 s in wireless mode,** the Lofree task calls `0x0800DC8C`, probably a heartbeat or status poll.

### How to log the radio traffic (options)

| Approach | Cost / risk | Notes |
|---|---|---|
| **Static decoding** of the 17 packet builders + the receive parser | Free, no risk | Gives message formats and meanings from code |
| **Logic analyser** on the radio's UART TX/RX | ~$10–15 (an fx2 "Saleae clone" + PulseView/sigrok), non-invasive | Both directions with real timing; PulseView detects the baud rate. Recommended |
| SWD debugger (if the PCB has SWDIO/SWCLK pads) | ~$10 CMSIS-DAP + pyOCD/OpenOCD | Breakpoint at `0x0800DCD8` and the receive handler; live, works in wireless mode |
| Firmware tap (copy traffic to raw HID) | Invasive | USB is deliberately shut down in wireless mode, so it would mean changing the mode/power logic. Last resort |

---

## 11. Suspects for a deeper look (found 2026-12-14)

The user sees the odd typing **plugged straight into a MacBook Pro too**, so DeskHop is ruled out. Forum reports for the Flow 2: stuck and auto-repeating keys (mostly wireless), unexpected double taps, and no backlight settings on battery.

### A. Very short column-release delay (affects wired and wireless) ⚠️ top suspect for double/phantom keys
- **The matrix is QMK `col2row`:** 18 columns (pin table at `0x0800E6AC`), 6 rows (`0x0800E6F4`). A column is released by switching it back to **input with pull-up**, so it floats back up slowly.
- **`matrix_output_unselect_delay()`** (`0x08006FFE`) busy-waits **144 CPU cycles** (`movs r0, #144` → `0x0800A464`, a DWT cycle-counter loop). The clock is **72 MHz** (see "Stage 2b" below), so that's **2.0 µs**. QMK's default `MATRIX_IO_DELAY` is **30 µs**.
- **Why it matters:** a column released through the chip's ~40 kΩ pull-up needs a few µs to rise. If it hasn't, a key held on column *c* can make the key on column *c+1* in the same row read as pressed for one scan. The margin changes with temperature, supply voltage (battery vs USB) and board capacitance, so the fault comes and goes.
- **Interaction with stage 2:** eager debounce acts on a single scan, so a one-scan misread becomes a keypress. Stock's defer debounce would usually have hidden it.
- **Fix:** lengthen the delay. Done in stage 2b, below. ~~"There's room in the `bf00` NOP sled at `0x08007004`"~~ is **wrong**: that sled is a separate function, `matrix_output_select_delay()`, called from `0x080070CE`. So the 6 bytes at `0x08006FFE` are all there is, and `movw` (4) + `b.w` (4) doesn't fit. Scanning 18 columns × 30 µs = 0.54 ms, which is fine.

### Stage 2b: built and emulator-tested, not flashed yet (2026-12-14)
`flow2_stage2b_eager_r8_l5_c2_d2160_64k.bin`, SHA-256 `c01ec43871c8f3e717b4411d07500f39db74893ec551fe38a5ecbea94ec8593c`. Sources and build in `stage2b/` (`make_stage2b.py`); results in `emulate_stage2b_results.txt`; how to flash it in FLASHING.md.

- **CPU clock = 72 MHz**, decoded from the clock init at `0x0800BA20` (ChibiOS `wb32_clock_init`, compare `os/hal/ports/WB32/WB32FQ95xx/hal_lld.c` in QMK's ChibiOS-Contrib):
  - `RCC->PLLSRC = 1` (HSE)
  - `PLLPRE = SRCEN | 1` → ÷2
  - `ANCTL->PLLCR = 0xC0` → ×12
  - `MAINCLKSRC = 2` (PLL)
  - `AHBPRE = 0` (÷1)
  - `CACHE->CR = 0x03000012`: 2 wait states, which ChibiOS only picks for 48–72 MHz.

  `SystemCoreClockUpdate` (`0x0800B9A0`) has the constant 4 × HSE = 48 000 000, so the crystal is 12 MHz, and 12 × 12 ÷ 2 = 72 MHz. `DWT->CYCCNT` counts HCLK, which is 72 MHz.
- **Delay:** `0x08006FFE` `movs r0,#144; b.w 0x0800A464` → `b.w 0x0800F498; nop`. The stub there is `mov.w r0,#2160; ldr r3,=0x0800A465; bx r3`: a tail call, so `delay_cycles` returns straight to `0x08007030`. **2160 cycles = 30.0 µs** (22.5 µs even at 96 MHz). The only caller is `0x0800702C` (a `bl` inside `0x0800702A`, which the column-read routine `0x08007090` tail-calls after each column). There are no literal references to `0x08006FFE`–`0x08007003`. The build script checks the original 6 bytes before patching them.
  - Gotcha: GNU `ld` won't link a `b.w` to a fixed address ("Unknown destination type (ARM/Thumb)"), even after `.thumb_set`. Calling through a C function pointer (as for `timer_read32`) works, and `make_stage2b.py` checks the exact 4-instruction shape of the stub.
- **Press confirmation:** a press is reported only when the key reads down on **2 consecutive scans**. A `pending[6]` bitmap is set on the first scan, turned into a press on the second, and cleared by any open scan. Cost: one scan of extra latency, and press bounce delays the press until two closed scans in a row. The state struct is now **exactly 256 bytes** (the `_Static_assert` still passes), and the magic changed to `0xDB0C2B02` because the layout changed.
- **Emulator:**
  - Glitches lasting 0.3 or 0.45 ms, 20 of them back to back, and a one-scan phantom next to a held key → **0 presses** (stage 2: 1 each).
  - Everything else is unchanged: press latency 0.5 ms (2.5 ms with 1.5 ms of press bounce), 3 and 6 ms drop-outs filtered, 10 ms drop-out doubled, double tap = 2, the hatch at 2010 ms and only for Esc+LShift ≥ 2 s, and the heap fallback gives stock 5 ms timing.
  - The delay path, run through the real `0x0800A464` loop with a simulated `CYCCNT`, gets r0 = 2160 and returns with a balanced stack.
- **Memory audit** (`audit_memory.py`, recreated): 3 seeds × 10 000 scans with random keys, single-scan glitches, a hatch hold and a simulated reboot. Every access from the patch was to its state, `RAW` (read), `COOKED`, the allocator pointer (read), ≤ 48 bytes of stack, or flash (read). With the heap pointer past `0x20006E00` there were 0 state accesses: only the stock debounce ran, using its own globals at `0x20002553`/`54`.
- **Limits:**
  - The emulator doesn't run the matrix scan, so whether 30 µs actually cures phantom reads can only be told on the keyboard.
  - A *persistent* phantom (the same misread on every scan while a neighbour is held) would get past the 2-scan check. Only the longer delay fixes that.
  - A single-scan glitch *inside* a key's release window still resets that window (release ~3 ms later), as in stage 2.

### B. Radio reports silently dropped by a "1-second rule" (wireless) ⚠️ top suspect for stuck/repeating keys
- `send_keyboard` for the radio (`0x0800CF9C`) checks a timestamp at `0x20003A4C`. If it's set and **more than 1 s old**, the report is **thrown away** (and the timestamp cleared). If the dropped report is a *release*, the computer thinks the key is still held → **stuck key + auto-repeat**.
- **When the timestamp is set:** the radio poll routine (`0x0800D690`), when the TX queue is idle, sends a keep-alive and sets it if the radio's status byte `0x200011CE` is > 54 (`0x36`).
- **When it's cleared:** when a specific 12-byte reply is received (`0x0800D82E`, after a `memcmp`).
- **Probably meant as:** "radio is asleep: use the first keypress to wake it". In practice it can throw away any report, including releases.

### C. Radio TX queue drops when full (wireless)
- `0x0800DCD8` returns 0 when the 312-byte ring is full (≤ 50 bytes per packet), and **no caller checks it**. A dropped release → stuck key.
- The link is probably **38400 baud** (a config value at `0x20000CE0`; not yet confirmed via `sdStart`): about 2.6 ms per keyboard packet, so the ring holds roughly 80 ms. Normal typing won't fill it; bursts with NKRO/mouse/battery packets might.

### D. Wired-mode USB send stall (for reference)
- `usb_endpoint_in_send()`, 100 ms timeout, then queued reports are thrown away (§9). Only triggers if the host stops reading. Unlikely on a Mac, but it's the same failure shape: dropped releases → stuck keys.

### E. Chip-identity "hang" check
- `0x0800EB58` runs before every radio packet. It reads factory info at `0x1FFFF200`, masks it with `0xF0003FFF`, and **hangs forever (`b .`)** unless the result is `0x30002980`. This is probably a vendor library's anti-clone check. Harmless on genuine hardware, but anything replacing the radio code must not trip it.

### F. Backlight / indicator idle timeout
- The LED state machine around `0x08004010`: a **10 s idle timer** (`movw r3, #10000` at `0x08004036`), then `0x080026E8(1)`, plus a 2 s step (`0x0800407A`) and blink patterns via `0x0800317C`/`0x080031AC`. Probably the "backlight goes off on battery" behaviour, and a candidate for a one-constant patch (for example 10 s → 60 s, up to 65535 ms with `movw`). The condition `r9 <= 3` (brightness or battery level?) still needs decoding.

### Suggested order
1. **A** (short, applies to all modes, matches "double taps"): **stage 2b built** (30 µs unselect delay + 2-scan press confirmation, above). Next: the user flashes it and checks typing.
2. **B + C** for wireless stuck keys: send a "release all" report after any dropped packet, or stop the 1 s rule from dropping releases.
3. **F** if a longer backlight timeout is wanted.


---

## 12. Doubled first letter when two keys go down together: found and fixed (2026-12-14)

**Symptom:** pressing two keys at the same moment (i+o, g+h, j+l, e+p, / + RShift) sometimes typed the first key twice: "iio". Another keyboard on the same Mac gave exactly even counts (24/24). With `keylog.html` on stage 2b, i+o doubled in **13 of 36 tries (36%)**, and every doubled try showed the same timing: `I↓ 0 · I↑ ~1 · I↓ ~2 · O↓ ~3 ms`. That's four reports one USB poll apart, and the release was far too short for any debounce (2b needs 8 ms open).

**Cause: Lofree code in `matrix_task` (`0x080069F8`), not QMK and not the switches.** For every key-down event it checks:

| Check | Where |
|---|---|
| Flag `0x20002544` ("last event was a press") is set | `0x08006A7E` |
| The new event is a press | `0x08006A84` |
| `matrix_previous` (`0x200044DC`, 24 bytes) is all zero, i.e. nothing was held in the previous scan | `0x08006A86`–`0x08006A9A` |
| This isn't the same key as the last event (`0x20002543` row, `0x20002541` col, `0x20002542` pressed) | `0x08006A9C`–`0x08006AB2` |

If all pass, it calls `action_exec()` **again for the previous key, as a press** (`0x08006AE6`). QMK's `register_code()` then finds that keycode already in the report and does its "force a new key press" (`del_key` → send → `add_key` → send). The computer gets `[I] [ ] [I] [I,O]`. Its purpose is unknown, perhaps a workaround for the radio losing the first press on wake, but it runs in every mode.

**Who doubles:** QMK walks the matrix row by row and column by column, and `matrix_previous[row]` is only updated once a row's columns are done (`0x08006B38`). So the "previous scan was empty" check still passes for the second key **only when it's in the same row** as the first. The **lower-column key of the pair** is replayed: g over h, i over o, e over p. Keys in different rows never trigger it. The user confirmed this on the keyboard, and the emulator's w+a scenario shows no replay. It only happens when both keys reach the debounced matrix in **the same scan** with **nothing held before**, which is why it's intermittent, and why rolling with a key already held never doubles. Stock's global 5 ms debounce makes "the same scan" much more likely, because it releases all changes together.

**Emulator (`emulate_keypipeline.py`):** runs the real `matrix_task` with RAM set up as the startup code does (.data from `0x0800EC4C`, .bss zeroed), the host driver set to the wired one (`host_driver` `0x200035FC` = `0x20000CE8`), and `dynamic_keymap_get_keycode` (`0x08007DD0`) serving the flash keymap, because emulated EEPROM is blank. It traps the driver's send functions. Stock and 2b both give `[I] [] [I] [I,O]` for i+o in one scan, which matches the hardware log exactly. One scan apart, or with a key already held, they give no replay.

**Fix, stage 2c:** stage 2b rebuilt with the release window back at **5 ms** (`--release-ms 5`; the user's choice, one byte at `0x0800F46E`), plus `0x08006A82` `cbz r1, 0x08006AEA` (`91 b3`) → `b.n 0x08006AEA` (`32 e0`), on top of stage 2b, so the block is always skipped. `0x08006AEA` still updates the flag and last-key bytes, so the idle check at `0x08006B4E` (which clears the keyboard if the raw matrix is empty while the flag is set) works as before. Emulator: `[I] [I,O]`, with the same reports as the "one scan apart" case. Image `flow2_stage2c_eager_r5_l5_c2_d2160_noreplay_64k.bin`, SHA-256 `f17936a1fc83a016aaa6294eb7e20290a45096f6e46c9203b5b68e882936c37a`. **Flashed 2026-12-14. The user can no longer reproduce the doubled letters.**

**Cross-row check:** an earlier prediction that the upper-row key would double across rows was wrong. The user couldn't reproduce it across rows, and the code agrees (see "Who doubles").

---

## 13. Space lag: VIA dual-function Space (2026-12-14)

**Symptom:** typed characters sometimes seemed to show up late and unevenly, like a buffer draining.

**Not the firmware's USB path:** every endpoint descriptor has `bInterval = 1` (config descriptor at `0x0800E7E7`), so the Mac polls each endpoint every 1 ms.

**Measured with the typing-lag test in `keylog.html`** (stage 2c, free typing):

| Run | Presses | Bunched (< 3 ms apart) | Bursts | Handler median / p95 | Frame median / p95 |
|---|---|---|---|---|---|
| Space set to dual-function in VIA | 255 | 27 (10.6%) | 26, **all Space + the next letter ~1 ms apart** | 3.9 / 14.3 ms | 6.0 / 19.9 ms |
| Space set to plain KC_SPC in VIA | 218 | **0** | 0 | 3.7 / 15.3 ms | 5.6 / 18.3 ms |

**Cause:** Space was a tap-hold key in the VIA keymap, which lives in EEPROM and overrides the flash default (plain `KC_SPC`, which the emulator sends right away). A tap-hold key is only sent once QMK decides it was a tap, at release or when the next key comes in. So every space arrived late by the time it was held, and during a roll it came out together with the next letter. The Mac side (handler and frame delay) was normal in both runs. **Fix:** make Space a plain key in VIA. No firmware change.
