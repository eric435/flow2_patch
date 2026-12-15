#!/usr/bin/env python3
"""Run a Flow 2 image's key pipeline in an ARM emulator and log every USB report.

Unlike emulate_debounce.py (debounce only), this runs the firmware's own
matrix_task (0x080069F8) on a debounced ("cooked") matrix that we set
directly, and lets it call through action_exec -> process_record ->
register_code -> host_keyboard_send exactly as on the keyboard. The wired host
driver's send functions (struct at 0x20000CE8) are trapped, and each report
they are given is printed.

RAM is set up the way the startup code (0x080000E0) does it: .data copied from
flash 0x0800EC4C to 0x20000C00-0x200011D4, .bss 0x200011D8-0x200049EC zeroed.
Helpers replaced with Python: dynamic_keymap_get_keycode (serves the flash
default keymap at 0x0800E130, since emulated EEPROM is blank), timer_read32, memset, memcmp, memcpy, the raw
column read 0x08007090 (reports the simulated raw matrix) and 0x08007168.

Needs `unicorn`.  Usage:
    python3 emulate_keypipeline.py IMAGE.bin [IMAGE.bin ...]
"""
import sys
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP)

FLASH, RAM, RAM_SIZE = 0x08000000, 0x20000000, 28 * 1024
DATA_LMA, DATA_START, DATA_END = 0x0800EC4C, 0x20000C00, 0x200011D4
BSS_START, BSS_END = 0x200011D8, 0x200049EC
MATRIX_TASK = 0x080069F8
COOKED, ROWS = 0x20004510, 6
HOST_DRIVER, WIRED_DRIVER = 0x200035FC, 0x20000CE8   # host_set_driver() at 0x08008D78
MODE_BYTE = 0x20000C78                       # 1 = wired
TIMER_READ, MEMSET, MEMCMP, MEMCPY = 0x08009254, 0x08000680, 0x0800052C, 0x08000594
RAW_COL_READ, RAW_SCAN_ALL = 0x08007090, 0x08007168
ACTION_EXEC = 0x08005764
DYN_KEYMAP_GET = 0x08007DD0          # dynamic_keymap_get_keycode(layer,row,col): EEPROM in the emulator is blank
KEYMAP_FLASH = 0x0800E130            # default keymap, 6x18 u16 per layer
RETURN_TRAP = 0x0800FF00
KEYS = {0x1A: "W", 0x04: "A", 0x0C: "I", 0x12: "O", 0x0A: "G", 0x0B: "H", 0x0D: "J", 0x0F: "L", 0x38: "/"}


class Board:
    def __init__(self, image: bytes):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(FLASH, 0x10000)
        uc.mem_write(FLASH, image[:0x10000])
        uc.mem_map(RAM, RAM_SIZE)
        uc.mem_map(0x40000000, 0x00030000)   # peripherals as plain memory
        uc.mem_map(0xE0000000, 0x00100000)   # system control space
        off = DATA_LMA - FLASH
        uc.mem_write(DATA_START, image[off:off + DATA_END - DATA_START])
        uc.mem_write(BSS_START, bytes(BSS_END - BSS_START))
        uc.mem_write(HOST_DRIVER, WIRED_DRIVER.to_bytes(4, "little"))
        uc.mem_write(MODE_BYTE, b"\x01")
        self.now_ms = 0
        self.raw = [0] * ROWS
        self.log = []
        drv = uc.mem_read(WIRED_DRIVER, 20)
        self.send_fns = {int.from_bytes(drv[i:i + 4], "little") & ~1: name for i, name in
                         ((4, "send_keyboard"), (8, "send_nkro"), (12, "send_mouse"), (16, "send_extra"))}
        self.image = image
        for a in (DYN_KEYMAP_GET, TIMER_READ, MEMSET, MEMCMP, MEMCPY, RAW_COL_READ, RAW_SCAN_ALL, *self.send_fns):
            uc.hook_add(UC_HOOK_CODE, self._stub, begin=a, end=a)
        uc.hook_add(UC_HOOK_CODE, self._on_action_exec, begin=ACTION_EXEC, end=ACTION_EXEC)

    def _ret(self, r0=0):
        uc = self.uc
        uc.reg_write(UC_ARM_REG_R0, r0 & 0xFFFFFFFF)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)

    def _on_action_exec(self, uc, addr, size, _):
        r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        col, row, pressed = r0 & 0xFF, (r0 >> 8) & 0xFF, (r1 >> 8) & 0xFF
        caller = (uc.reg_read(UC_ARM_REG_LR) & ~1) - 4
        self.log.append(f"    action_exec(row {row}, col {col}, {'press' if pressed else 'release'})"
                        f"  from 0x{caller:08X}")

    def _stub(self, uc, addr, size, _):
        r = uc.reg_read
        if addr == DYN_KEYMAP_GET:         # serve the flash default keymap
            layer, row, col = r(UC_ARM_REG_R0), r(UC_ARM_REG_R1), r(UC_ARM_REG_R2)
            off = KEYMAP_FLASH - FLASH + 2 * (layer * 108 + row * 18 + col)
            self._ret(int.from_bytes(self.image[off:off + 2], "little"))
        elif addr == TIMER_READ:
            self._ret(self.now_ms)
        elif addr == MEMSET:
            uc.mem_write(r(UC_ARM_REG_R0), bytes([r(UC_ARM_REG_R1) & 0xFF]) * r(UC_ARM_REG_R2))
            self._ret(r(UC_ARM_REG_R0))
        elif addr == MEMCMP:
            a = uc.mem_read(r(UC_ARM_REG_R0), r(UC_ARM_REG_R2))
            b = uc.mem_read(r(UC_ARM_REG_R1), r(UC_ARM_REG_R2))
            self._ret(0 if a == b else 1)
        elif addr == MEMCPY:
            dst, src, n = r(UC_ARM_REG_R0), r(UC_ARM_REG_R1), r(UC_ARM_REG_R2)
            uc.mem_write(dst, bytes(uc.mem_read(src, n)))
            self._ret(dst)
        elif addr == RAW_COL_READ:           # (rows_buf, col, mask): OR in this column's raw bits
            buf, col = r(UC_ARM_REG_R0), r(UC_ARM_REG_R1)
            for row in range(ROWS):
                if self.raw[row] >> col & 1:
                    v = int.from_bytes(uc.mem_read(buf + 4 * row, 4), "little") | (1 << col)
                    uc.mem_write(buf + 4 * row, v.to_bytes(4, "little"))
            self._ret(0)
        elif addr == RAW_SCAN_ALL:
            self._ret(0)
        else:
            rep = bytes(uc.mem_read(r(UC_ARM_REG_R0), 8))
            keys = [KEYS.get(k, f"0x{k:02X}") for k in rep[2:8] if k]
            self.log.append(f"  → {self.send_fns[addr]} [{', '.join(keys)}]  mods=0x{rep[0]:02X}"
                            f"  bytes={rep.hex(' ')}")
            self._ret(0)

    def scan(self, cooked_rows, t_ms):
        """One keyboard_task pass: debounced matrix = cooked_rows (raw = same)."""
        uc = self.uc
        self.now_ms = t_ms
        self.raw = list(cooked_rows)
        uc.mem_write(COOKED, b"".join(v.to_bytes(4, "little") for v in cooked_rows))
        uc.reg_write(UC_ARM_REG_SP, RAM + 0x0C00)   # PSP top, as ChibiOS main runs
        uc.reg_write(UC_ARM_REG_LR, RETURN_TRAP | 1)
        uc.emu_start(MATRIX_TASK | 1, RETURN_TRAP, count=2_000_000)


def bit(row, col):
    m = [0] * ROWS
    m[row] = 1 << col
    return m


def merge(*ms):
    return [sum(m[r] for m in ms) for r in range(ROWS)]


I, O = bit(2, 8), bit(2, 9)
EMPTY = [0] * ROWS
SCENARIOS = [
    ("I and O pressed in the SAME scan (both seen down together)",
     [(10, merge(I, O)), (80, EMPTY)]),
    ("I pressed, O pressed one scan later",
     [(10, I), (11, merge(I, O)), (80, EMPTY)]),
    ("O and I pressed in the same scan, O released first (control: different order on release)",
     [(10, merge(I, O)), (70, I), (80, EMPTY)]),
    ("I held, then J and L pressed in the same scan (something already held)",
     [(10, I), (30, merge(I, bit(3, 7), bit(3, 9))), (80, EMPTY)]),
    ("W (row 2) and A (row 3) pressed in the same scan (different rows)",
     [(10, merge(bit(2, 2), bit(3, 1))), (80, EMPTY)]),
    ("J and L pressed in the same scan (the earlier j/l test)",
     [(10, merge(bit(3, 7), bit(3, 9))), (80, EMPTY)]),
]


def main(paths):
    for p in paths:
        img = open(p, "rb").read()
        print(f"\n================ {p.rsplit('/', 1)[-1]} ================")
        for name, steps in SCENARIOS:
            b = Board(img)
            print(f"\n{name}")
            for t, m in steps:
                b.log.append(f"  t={t} ms  matrix rows 2/3 = {m[2]:#07x} / {m[3]:#07x}")
                try:
                    b.scan(m, t)
                except UcError as e:
                    pc = b.uc.reg_read(UC_ARM_REG_PC)
                    b.log.append(f"  !! emulation stopped: {e} at pc=0x{pc:08X}")
                    break
            print("\n".join(b.log))
            reports = sum("→" in line for line in b.log)
            print(f"  reports sent: {reports}")


if __name__ == "__main__":
    main(sys.argv[1:])
