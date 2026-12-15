#!/usr/bin/env python3
"""Run a Flow 2 firmware image's debounce in an ARM emulator with simulated key bounce.

Decodes the `bl` at 0x080071BA (the firmware's only debounce call) and
executes whatever it points to: the stock QMK sym_defer_g at 0x080071D8,
or the stage 2 replacement at 0x0800F300. The call is
debounce(raw, cooked, 6, changed).
Firmware helpers are replaced with Python versions: timer_read32,
timer_elapsed, memcmp, memcpy and reset_keyboard. Only 28 KiB of RAM is
mapped, as the firmware's linker script assumes, and RAM that startup does
not clear is filled with garbage.

Patched images (file name contains "patched" or "stage2b") are also checked
against the expected behaviour (press count, worst press latency, hatch); the
release window is read from "_r<N>_" in the name (default 8). The
column-release delay path (0x08006FFE) of every image is run with a simulated
DWT cycle counter. Exits non-zero if any check fails.

Needs `unicorn`.  Usage:
    python3 emulate_debounce.py IMAGE.bin [IMAGE.bin ...]
"""
import random
import re
import sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_LR, UC_ARM_REG_PC,
                               UC_ARM_REG_SP)

FLASH, RAM, RAM_SIZE = 0x08000000, 0x20000000, 28 * 1024
CALL_SITE = 0x080071BA
TIMER_READ, TIMER_ELAPSED = 0x08009254, 0x080091BE
MEMCMP, MEMCPY = 0x0800052C, 0x08000594
RESET_KEYBOARD = 0x08005554
MEMCORE_BASEMEM = 0x200045A8
BSS_END = 0x200049EC
RAW, COOKED = 0x200044F8, 0x20004510
ROWS = 6
RETURN_TRAP = 0x0800FF00
SCAN_US = 500
DELAY_SITE = 0x08006FFE          # matrix_output_unselect_delay()
UNSELECT_DELAY_CALLER = 0x0800702A  # push {r3,lr}; bl 0x08006FFE; pop {r3,pc}
DELAY_CYCLES_FN = 0x0800A464
DWT_CYCCNT = 0xE0001004


def decode_bl(hw: bytes, at: int) -> int:
    h1, h2 = int.from_bytes(hw[:2], "little"), int.from_bytes(hw[2:4], "little")
    assert h1 >> 11 == 0b11110 and h2 >> 14 == 0b11 and (h2 >> 12) & 1, "not a BL"
    s = (h1 >> 10) & 1
    i1, i2 = ~((h2 >> 13) & 1 ^ s) & 1, ~((h2 >> 11) & 1 ^ s) & 1
    off = (s << 24) | (i1 << 23) | (i2 << 22) | ((h1 & 0x3FF) << 12) | ((h2 & 0x7FF) << 1)
    if s:
        off -= 1 << 25
    return at + 4 + off


class Board:
    def __init__(self, image: bytes, heap_top=0x20005000, seed=1):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(FLASH, 0x10000)
        uc.mem_write(FLASH, image[:0x10000])
        uc.mem_map(RAM, RAM_SIZE)
        rnd = random.Random(seed)                         # startup only clears .bss
        uc.mem_write(BSS_END, bytes(rnd.randrange(256) for _ in range(RAM + RAM_SIZE - BSS_END)))
        uc.mem_write(MEMCORE_BASEMEM, heap_top.to_bytes(4, "little"))
        uc.mem_write(COOKED, bytes(4 * ROWS))
        self.entry = decode_bl(image[CALL_SITE - FLASH:CALL_SITE - FLASH + 4], CALL_SITE)
        self.now_ms = 0
        self.resets = []
        for a in (TIMER_READ, TIMER_ELAPSED, MEMCMP, MEMCPY, RESET_KEYBOARD):
            uc.hook_add(UC_HOOK_CODE, self._stub, begin=a, end=a)
        self.prev_raw = [0] * ROWS

    def _ret(self, r0):
        uc = self.uc
        uc.reg_write(UC_ARM_REG_R0, r0 & 0xFFFFFFFF)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)

    def _stub(self, uc, addr, size, _):
        r = uc.reg_read
        if addr == TIMER_READ:
            self._ret(self.now_ms)
        elif addr == TIMER_ELAPSED:
            self._ret(self.now_ms - r(UC_ARM_REG_R0))
        elif addr == MEMCMP:
            a = uc.mem_read(r(UC_ARM_REG_R0), r(UC_ARM_REG_R2))
            b = uc.mem_read(r(UC_ARM_REG_R1), r(UC_ARM_REG_R2))
            self._ret(0 if a == b else 1)
        elif addr == MEMCPY:
            dst, src, n = r(UC_ARM_REG_R0), r(UC_ARM_REG_R1), r(UC_ARM_REG_R2)
            uc.mem_write(dst, bytes(uc.mem_read(src, n)))
            self._ret(dst)
        elif addr == RESET_KEYBOARD:
            self.resets.append(self.now_ms)
            self._ret(0)

    def scan(self, raw_rows):
        uc = self.uc
        changed = raw_rows != self.prev_raw
        self.prev_raw = list(raw_rows)
        uc.mem_write(RAW, b"".join(v.to_bytes(4, "little") for v in raw_rows))
        for reg, val in ((UC_ARM_REG_R0, RAW), (UC_ARM_REG_R1, COOKED),
                         (UC_ARM_REG_R2, ROWS), (UC_ARM_REG_R3, int(changed)),
                         (UC_ARM_REG_SP, RAM + 0x0C00), (UC_ARM_REG_LR, RETURN_TRAP | 1)):
            uc.reg_write(reg, val)
        uc.emu_start(self.entry | 1, RETURN_TRAP, count=20_000)
        c = uc.mem_read(COOKED, 4 * ROWS)
        return [int.from_bytes(c[i * 4:i * 4 + 4], "little") for i in range(ROWS)]


def run(image, events, until_ms, **kw):
    """events: list of (t_ms, row, col, pressed). Returns (cooked log, reset times)."""
    b = Board(image, **kw)
    raw, cooked_prev = [0] * ROWS, [0] * ROWS
    log, ev = [], sorted(events)
    t_us = 0
    while t_us <= until_ms * 1000:
        b.now_ms = t_us // 1000
        while ev and ev[0][0] * 1000 <= t_us:
            _, row, col, down = ev.pop(0)
            raw[row] = raw[row] | (1 << col) if down else raw[row] & ~(1 << col)
        cooked = b.scan(raw)
        for row in range(ROWS):
            diff = cooked[row] ^ cooked_prev[row]
            for col in range(32):
                if diff >> col & 1:
                    log.append((t_us / 1000, row, col, bool(cooked[row] >> col & 1)))
        cooked_prev = cooked
        t_us += SCAN_US
    return log, b.resets, hex(b.entry)


def key(t, row, col, pattern):
    """pattern: list of (offset_ms, pressed) contact transitions starting at t."""
    return [(t + dt, row, col, down) for dt, down in pattern]


# (name, events, run_ms, Board kwargs, expectation note, stage 2b checks)
# stage 2b checks: presses = exact count, lat = worst first-press latency (ms),
# reset = whether the hatch must fire. One scan is 0.5 ms here, so a confirmed
# press arrives 0.5 ms after the contact closes (stage 2: 0 ms).
SCENARIOS = [
    ("clean tap (no bounce)", key(10, 2, 3, [(0, 1), (60, 0)]), 200, {}, None,
     dict(presses=1, lat=0.5, reset=False)),
    ("press bounce 1.5 ms", key(10, 2, 3, [(0, 1), (0.5, 0), (1, 1), (1.5, 0), (2, 1), (60, 0)]),
     200, {}, None, dict(presses=1, lat=2.5, reset=False)),
    ("release bounce 2 ms", key(10, 2, 3, [(0, 1), (60, 0), (60.5, 1), (61, 0), (62, 1), (62.5, 0)]),
     200, {}, None, dict(presses=1, lat=0.5, reset=False)),
    ("very short tap (3 ms)", key(10, 2, 3, [(0, 1), (3, 0)]), 200, {}, None,
     dict(presses=1, lat=0.5, reset=False)),
    ("held key drops out for 3 ms", key(10, 2, 3, [(0, 1), (20, 0), (23, 1), (60, 0)]), 200, {}, None,
     dict(presses=1, lat=0.5, reset=False)),
    ("held key drops out for 6 ms", key(10, 2, 3, [(0, 1), (20, 0), (26, 1), (60, 0)]), 200, {}, None,
     dict(presses=1, lat=0.5, reset=False)),
    ("held key drops out for 10 ms", key(10, 2, 3, [(0, 1), (20, 0), (30, 1), (60, 0)]), 200, {}, None,
     dict(presses=2, lat=0.5, reset=False)),
    ("fast roll: 5 keys, a new transition every 3 ms",
     [e for i in range(5) for e in key(10 + 3 * i, 2, 3 + i, [(0, 1), (25, 0)])], 200, {}, None,
     dict(presses=5, lat=0.5, reset=False)),
    ("same key tapped twice, 15 ms apart (real double tap)",
     key(10, 2, 3, [(0, 1), (30, 0), (45, 1), (75, 0)]), 200, {}, None,
     dict(presses=2, lat=0.5, reset=False)),
    ("hatch: Esc+LShift held 2.5 s", key(10, 0, 0, [(0, 1), (2500, 0)]) + key(10, 4, 0, [(0, 1), (2500, 0)]),
     2600, {}, "reset", dict(presses=2, lat=0.5, reset=True)),
    ("hatch negative: Esc alone held 3 s", key(10, 0, 0, [(0, 1), (3000, 0)]), 3100, {}, "no reset",
     dict(presses=1, lat=0.5, reset=False)),
    ("hatch negative: Esc+LShift held 1.5 s", key(10, 0, 0, [(0, 1), (1500, 0)]) + key(10, 4, 0, [(0, 1), (1500, 0)]),
     1600, {}, "no reset", dict(presses=2, lat=0.5, reset=False)),
    ("heap grew past 0x20006E00 -> must fall back to stock",
     key(10, 2, 3, [(0, 1), (60, 0)]), 200, {"heap_top": 0x20006F80}, "stock timing (5 ms)",
     dict(presses=1, lat=5.0, reset=False)),
    # --- stage 2b: one-scan misreads must not become keypresses ---
    ("single-scan glitch: contact 0.3 ms, seen by one scan",
     key(10, 2, 3, [(0, 1), (0.3, 0)]), 200, {}, "stage 2b: no press",
     dict(presses=0, lat=None, reset=False)),
    ("single-scan glitch: contact 0.45 ms (just under one scan)",
     key(10, 2, 3, [(0, 1), (0.45, 0)]), 200, {}, "stage 2b: no press",
     dict(presses=0, lat=None, reset=False)),
    ("repeated single-scan glitches: 20, one every 1 ms",
     [e for i in range(20) for e in key(10 + i, 2, 3, [(0, 1), (0.3, 0)])], 200, {}, "stage 2b: no press",
     dict(presses=0, lat=None, reset=False)),
    ("phantom neighbour: (2,3) held, (2,4) reads down for one scan",
     key(10, 2, 3, [(0, 1), (60, 0)]) + key(30, 2, 4, [(0, 1), (0.3, 0)]), 200, {}, "stage 2b: 1 press",
     dict(presses=1, lat=0.5, reset=False)),
    ("single-scan glitch inside the release window (release at 60, glitch at 63)",
     key(10, 2, 3, [(0, 1), (60, 0), (63, 1), (63.3, 0)]), 200, {}, "1 press, release later",
     dict(presses=1, lat=0.5, reset=False)),
]


def summarize(log, events):
    presses = [e for e in log if e[3]]
    releases = [e for e in log if not e[3]]
    first_down, last_up = {}, {}
    for t, r, c, d in sorted(events):
        if d:
            first_down.setdefault((r, c), t)
        else:
            last_up[(r, c)] = t
    lat, seen = [], set()
    for t, r, c, _ in presses:
        if (r, c) not in seen:
            seen.add((r, c))
            lat.append(round(t - first_down[(r, c)], 1))
    rel_lat = [round(t - last_up[(r, c)], 1) for t, r, c, _ in releases if (r, c) in last_up][-1:]
    return len(presses), lat, rel_lat


def is_patched(name):
    return "patched" in name or "stage2b" in name or "stage2c" in name


def release_ms(name):
    m = re.search(r"_r(\d+)_", name)
    return int(m.group(1)) if m else 8


def check_2b(exp, n, lat, resets):
    bad = []
    if n != exp["presses"]:
        bad.append(f"presses {n} != {exp['presses']}")
    if exp["lat"] is not None and (not lat or max(lat) > exp["lat"]):
        bad.append(f"press latency {lat} > {exp['lat']}")
    if bool(resets) != exp["reset"]:
        bad.append(f"reset {resets} but expected {'one' if exp['reset'] else 'none'}")
    if exp["reset"] and resets and not (2000 <= resets[0] <= 2020):
        bad.append(f"hatch fired at {resets[0]} ms, expected ~2010")
    return bad


def run_delay_path(image: bytes, cycles_per_read=7):
    """Run 0x0800702A (the matrix scan's call to matrix_output_unselect_delay)
    through the real delay_cycles loop at 0x0800A464, with DWT->CYCCNT
    advancing by `cycles_per_read` on every read. Returns (r0 passed to
    delay_cycles, simulated cycles waited, returned to caller?, sp balanced?,
    data reads outside flash and DWT)."""
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(FLASH, 0x10000)
    uc.mem_write(FLASH, image[:0x10000])
    uc.mem_map(RAM, RAM_SIZE)
    uc.mem_map(0xE0001000, 0x1000)
    seen = {"r0": None, "cyc": 1000, "reads": 0, "other": []}

    def on_read(uc_, access, addr, size, value, _):
        if addr == DWT_CYCCNT:
            seen["cyc"] += cycles_per_read
            seen["reads"] += 1
            uc_.mem_write(DWT_CYCCNT, (seen["cyc"] & 0xFFFFFFFF).to_bytes(4, "little"))
        elif not FLASH <= addr < FLASH + 0x10000 and not RAM + 0x0B00 <= addr < RAM + 0x0C00:
            seen["other"].append(hex(addr))

    def on_enter(uc_, addr, size, _):
        seen["r0"] = uc_.reg_read(UC_ARM_REG_R0)
        seen["start"] = seen["cyc"]

    uc.hook_add(UC_HOOK_MEM_READ, on_read)
    uc.hook_add(UC_HOOK_CODE, on_enter, begin=DELAY_CYCLES_FN, end=DELAY_CYCLES_FN)
    uc.mem_write(DWT_CYCCNT, seen["cyc"].to_bytes(4, "little"))
    sp0 = RAM + 0x0C00
    uc.reg_write(UC_ARM_REG_SP, sp0)
    uc.reg_write(UC_ARM_REG_LR, RETURN_TRAP | 1)
    uc.reg_write(UC_ARM_REG_R0, 5)        # column index, as the scan passes it
    uc.emu_start(UNSELECT_DELAY_CALLER | 1, RETURN_TRAP, count=100_000)
    returned = uc.reg_read(UC_ARM_REG_PC) == RETURN_TRAP
    # cycles counted from the delay loop's first CYCCNT read (its start time)
    waited = seen["cyc"] - seen["start"] - cycles_per_read
    return seen["r0"], waited, returned, uc.reg_read(UC_ARM_REG_SP) == sp0, seen["other"]


def main(paths):
    images = {p.rsplit("/", 1)[-1]: open(p, "rb").read() for p in paths}
    failures = []
    for name, events, ms, kw, expect, exp2b in SCENARIOS:
        print(f"\n{name}" + (f"   [expect: {expect}]" if expect else ""))
        for p, img in images.items():
            log, resets, entry = run(img, events, ms, **kw)
            n, lat, rel = summarize(log, events)
            extra = f"  resets at ms={resets}" if resets else ""
            verdict = ""
            if is_patched(p):
                exp = dict(exp2b)
                # a 6 ms drop-out is only filtered when the release window is longer than 6 ms
                if name == "held key drops out for 6 ms" and release_ms(p) <= 6:
                    exp["presses"] = 2
                bad = check_2b(exp, n, lat, resets)
                verdict = "  PASS" if not bad else "  FAIL: " + "; ".join(bad)
                failures += [f"{p}: {name}: {b}" for b in bad]
            print(f"  {p:44s} entry={entry} presses={n:<2} press lat={lat} release lat={rel}{extra}{verdict}")

    print("\ncolumn-release delay: 0x0800702A -> 0x08006FFE -> ... -> delay_cycles(0x0800A464),"
          " DWT->CYCCNT simulated (+7 per read)")
    for p, img in images.items():
        r0, waited, returned, sp_ok, other = run_delay_path(img)
        line = (f"  {p:44s} r0={r0:<5} waited={waited} cycles ({waited / 72:.1f} us at 72 MHz)"
                f" returned={returned} sp_balanced={sp_ok} stray_reads={other}")
        if is_patched(p):
            ok = r0 == 2160 and 2160 <= waited < 2160 + 14 and returned and sp_ok and not other
            line += "  PASS" if ok else "  FAIL"
            if not ok:
                failures.append(f"{p}: delay path")
        print(line)

    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        sys.exit(1)
    if any(is_patched(p) for p in images):
        print("\nall checks on the patched image(s) passed")


if __name__ == "__main__":
    main(sys.argv[1:])
