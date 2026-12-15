#!/usr/bin/env python3
"""Memory-access audit for a patched Flow 2 image's debounce (stage 2 / 2b).

Runs the image's debounce in the emulator rig (emulate_debounce.Board) while
keys are mashed at random, with single-scan glitches, a held Esc+LShift
(hatch), and a simulated reboot (timer going backwards). Every data read and
write is logged with the PC that made it, and must fall inside:

    the patch's own state   0x20006E00-0x20006F00   read/write
    RAW matrix              0x200044F8-0x20004510   read only
    COOKED matrix           0x20004510-0x20004528   read/write
    allocator pointer       0x200045A8-0x200045AC   read only
    stack                   below 0x20000C00        read/write
    flash                   0x08000000-0x08010000   read only

A second run with the heap pointer past 0x20006E00 checks that the patch
then never touches its state RAM (it must hand over to the stock debounce).
In that run the stock debounce's own accesses (its .bss globals) are listed
for information; the region rules apply to the patch's code only.
Exits non-zero on any violation.

Needs `unicorn`.  Usage:  python3 audit_memory.py IMAGE.bin
"""
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # works under python -I too
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE  # noqa: E402
from unicorn.arm_const import UC_ARM_REG_PC  # noqa: E402
from emulate_debounce import Board, RAM, RAW, COOKED, MEMCORE_BASEMEM, ROWS, FLASH  # noqa: E402

PATCH_LO, PATCH_HI = 0x0800F300, 0x0800F500
STACK_TOP = RAM + 0x0C00
REGIONS = [  # name, lo, hi, writable
    ("state", 0x20006E00, 0x20006F00, True),
    ("RAW", RAW, RAW + 4 * ROWS, False),
    ("COOKED", COOKED, COOKED + 4 * ROWS, True),
    ("allocator ptr", MEMCORE_BASEMEM, MEMCORE_BASEMEM + 4, False),
    ("stack", RAM + 0x0800, STACK_TOP, True),
    ("flash", FLASH, FLASH + 0x10000, False),
]


def audit(image, seed, scans, heap_top=0x20005000, hatch=(2000, 6400), reboot_at=7000):
    b = Board(image, heap_top=heap_top, seed=seed)
    counts, bad, by_pc = Counter(), [], Counter()
    lowest_sp = [STACK_TOP]

    def on_mem(uc, access, addr, size, value, _):
        pc = uc.reg_read(UC_ARM_REG_PC)
        w = access == UC_MEM_WRITE
        in_patch = PATCH_LO <= pc < PATCH_HI
        by_pc["patch" if in_patch else "other"] += 1
        for name, lo, hi, writable in REGIONS:
            if lo <= addr and addr + size <= hi:
                if w and not writable:
                    bad.append(f"write to read-only {name} {addr:#x} from pc {pc:#x}")
                counts[(name, "W" if w else "R", "patch" if in_patch else "other")] += 1
                if name == "stack":
                    lowest_sp[0] = min(lowest_sp[0], addr)
                return
        if in_patch:
            bad.append(f"{'write' if w else 'read'} {addr:#x} ({size}) from pc {pc:#x}")
        else:   # the stock debounce (fallback) using its own globals: not the patch
            counts[(f"stock {addr:#x}", "W" if w else "R", "other")] += 1

    b.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, on_mem)
    rnd = random.Random(seed)
    raw = [0] * ROWS
    t_us = 0
    for i in range(scans):
        if i == reboot_at:               # reboot: ms timer starts again from 0
            t_us = 0
        b.now_ms = t_us // 1000
        if rnd.random() < 0.05:          # a key changes
            r, c = rnd.randrange(ROWS), rnd.randrange(18)
            raw[r] ^= 1 << c
        scan = list(raw)
        if rnd.random() < 0.02:          # a single-scan glitch on a random key
            r, c = rnd.randrange(ROWS), rnd.randrange(18)
            scan[r] ^= 1 << c
        if hatch and hatch[0] <= i < hatch[1]:
            scan[0] |= 1
            scan[4] |= 1
        b.scan(scan)
        t_us += 500
    return counts, bad, by_pc, STACK_TOP - lowest_sp[0], b.resets


def main(path):
    image = open(path, "rb").read()
    print(f"memory audit: {Path(path).name}")
    failed = False
    for seed in (1, 2, 3):
        counts, bad, by_pc, depth, resets = audit(image, seed, 10_000)
        print(f"\n  seed {seed}: 10000 scans (5 s), random keys + single-scan glitches,"
              f" Esc+LShift held scans 2000-6400, reboot at scan 7000")
        for (name, rw, who), n in sorted(counts.items()):
            print(f"    {name:14s} {rw} by {who:5s}: {n}")
        print(f"    accesses by PC: {dict(by_pc)}; stack used {depth} bytes;"
              f" hatch reset_keyboard() calls at ms {resets}")
        print(f"    violations: {len(bad)}" + "".join(f"\n      {x}" for x in bad[:20]))
        failed |= bool(bad) or by_pc["other"] > 0 or not resets

    counts, bad, by_pc, depth, resets = audit(image, 4, 2000, heap_top=0x20006F80, hatch=None,
                                              reboot_at=None)
    state = sum(n for (name, _, _), n in counts.items() if name == "state")
    print(f"\n  heap pointer at 0x20006F80 (past the state): 2000 scans")
    for (name, rw, who), n in sorted(counts.items()):
        print(f"    {name:14s} {rw} by {who:5s}: {n}")
    print(f"    state accesses: {state} (must be 0); violations: {len(bad)}")
    failed |= bool(bad) or state != 0

    print("\n  RESULT: " + ("FAIL" if failed else "PASS: every access inside the allowed regions"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1])
