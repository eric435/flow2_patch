#!/usr/bin/env python3
"""Build a patched Lofree Flow 2 firmware image from your own stock dump.

Three changes to the stock firmware, nothing else:

  1. Debounce: the call to QMK's sym_defer_g at 0x080071BA is pointed at
     patch/eager_debounce.c (placed in unused flash at 0x0800F300). Presses are
     reported after 2 consecutive scans (~0.5-1 ms), releases after RELEASE_MS
     of continuous "open", per key. Includes the Esc+LShift 2 s DFU hatch.
  2. Column-release delay: matrix_output_unselect_delay() at 0x08006FFE waits
     30 us (QMK's default) instead of 2 us.
  3. No "replay last key": skips Lofree's block in matrix_task that re-presses
     the previous key when two keys in the same row go down in the same scan,
     which typed the first letter twice (`cbz` -> `b.n` at 0x08006A82).

Every overwritten byte is checked against the expected stock bytes first, and
the script refuses to write an image if anything outside the intended ranges
changes or the input isn't the known stock firmware.

Input: the stock firmware, either a full dump or its first 64 KiB. Only the
first 64 KiB (all the code) is checked and used.
Output: firmware/builds/flow2_patched_r<R>_l<L>_d<D>[_replay].bin (64 KiB).

Usage:
    python3 build.py [--stock PATH] [--release-ms 5] [--lockout-ms 5]
                     [--delay-cycles 2160] [--keep-replay]

Needs arm-none-eabi-gcc / objcopy / nm / objdump on PATH.
"""
import argparse
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH_DIR = HERE / "patch"
DEFAULT_STOCK = HERE / "firmware" / "stock" / "flow2_stock_64k.bin"
OUT_DIR = HERE / "firmware" / "builds"

STOCK_64K_SHA256 = "3075b0fa60066ea0000c27b828c2796d2cba8600e3efd90039ab4c50c81e39e9"

FLASH = 0x08000000
IMAGE_SIZE = 0x10000
PATCH_ADDR = 0x0800F300
STOCK_END = 0x0800F22C           # stock code + .data initialisers end here; zeros after
CALL_SITE = 0x080071BA           # bl debounce (the only call)
STOCK_DEBOUNCE = 0x080071D8
DELAY_SITE = 0x08006FFE          # matrix_output_unselect_delay()
DELAY_CYCLES_FN = 0x0800A464     # busy-wait r0 cycles on DWT->CYCCNT
STOCK_DELAY_CYCLES = 144
HCLK_HZ = 72_000_000             # 12 MHz HSE x PLL 12 / 2
REPLAY_SITE = 0x08006A82         # cbz r1, 0x08006AEA  ->  b.n 0x08006AEA
REPLAY_OLD, REPLAY_NEW = bytes.fromhex("91b3"), bytes.fromhex("32e0")


def _branch32(src: int, dst: int, link: bool) -> bytes:
    """Thumb-2 BL (link) or B.W (encoding T4) at `src` to `dst`."""
    off = dst - (src + 4)
    assert off % 2 == 0 and -(1 << 24) <= off < (1 << 24)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~i1 ^ s) & 1, (~i2 ^ s) & 1
    imm10, imm11 = (off >> 12) & 0x3FF, (off >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | imm11
    return hw1.to_bytes(2, "little") + hw2.to_bytes(2, "little")


THUMB_NOP = bytes.fromhex("00bf")
STOCK_DELAY_BYTES = bytes([STOCK_DELAY_CYCLES, 0x20]) + _branch32(DELAY_SITE + 2, DELAY_CYCLES_FN, False)
assert STOCK_DELAY_BYTES.hex() == "902003f030ba"
assert 0xE000 | ((0x08006AEA - (REPLAY_SITE + 4)) // 2) == int.from_bytes(REPLAY_NEW, "little")


def load_stock(path: Path) -> bytes:
    """Accept a full dump of any size >= 64 KiB, or just the first 64 KiB.

    Only the first 64 KiB holds code and is checked. Flash above it may hold
    the user's VIA settings, which differ from keyboard to keyboard."""
    data = path.read_bytes()
    if len(data) < IMAGE_SIZE:
        sys.exit(f"refusing: {path} is smaller than 64 KiB")
    data = data[:IMAGE_SIZE]
    digest = hashlib.sha256(data).hexdigest()
    if digest != STOCK_64K_SHA256:
        sys.exit(f"refusing: the first 64 KiB of {path} is not the known stock firmware "
                 f"(sha256 {digest}).\nA different firmware version or board variant needs "
                 "every address in this script re-checked.")
    if any(data[STOCK_END - FLASH:]):
        sys.exit("refusing: the flash after the stock image isn't empty")
    return data


def build_patch(release_ms: int, lockout_ms: int, delay_cycles: int, work: Path):
    elf, out = work / "eager_debounce.elf", work / "eager_debounce.bin"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m3", "-mthumb", "-Os", "-std=c11",
                    "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-fno-builtin",
                    "-fno-tree-loop-distribute-patterns", "-ffunction-sections", "-nostdlib",
                    f"-DRELEASE_MS={release_ms}", f"-DPRESS_LOCKOUT_MS={lockout_ms}",
                    f"-DUNSELECT_DELAY_CYCLES={delay_cycles}",
                    "-T", str(PATCH_DIR / "patch.ld"), "-o", str(elf),
                    str(PATCH_DIR / "eager_debounce.c")], check=True)
    subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", "-j", ".text", str(elf), str(out)],
                   check=True)
    syms = subprocess.run(["arm-none-eabi-nm", str(elf)], check=True,
                          capture_output=True, text=True).stdout
    addr = {l.split()[2]: int(l.split()[0], 16) for l in syms.splitlines() if len(l.split()) == 3}
    if addr.get("eager_debounce") != PATCH_ADDR:
        sys.exit(f"eager_debounce is not at {PATCH_ADDR:#x}")
    if "unselect_delay" not in addr:
        sys.exit("unselect_delay missing from the patch")
    if any(l.split()[0] == "U" for l in syms.splitlines()):
        sys.exit("patch references external symbols")
    check_stub(elf, addr["unselect_delay"], delay_cycles)
    return out.read_bytes(), addr["unselect_delay"]


def check_stub(elf: Path, stub: int, cycles: int) -> None:
    """The stub must be exactly: r0 = cycles; r3 = 0x0800A465 (literal); bx r3."""
    dis = subprocess.run(["arm-none-eabi-objdump", "-d", "--disassemble=unselect_delay", str(elf)],
                         check=True, capture_output=True, text=True).stdout
    lines = [l.split("\t") for l in dis.splitlines() if l.startswith(" 800")]
    ins = [(int(l[0].strip(" :"), 16), " ".join(x.strip() for x in l[2:])) for l in lines]
    text = [t.split("@")[0].strip() for _, t in ins]
    ok = (len(ins) == 4 and ins[0][0] == stub
          and text[0] in (f"mov.w r0, #{cycles}", f"movw r0, #{cycles}")
          and text[1].startswith("ldr r3, [pc, #") and text[2] == "bx r3"
          and text[3] == f".word 0x{DELAY_CYCLES_FN | 1:08x}")
    if ok:
        imm = int(text[1].split("#")[1].rstrip("]"))
        ok = ((ins[1][0] + 4) & ~3) + imm == ins[3][0]
    if not ok:
        sys.exit("unexpected unselect_delay code:\n" + dis)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--stock", type=Path, default=DEFAULT_STOCK,
                    help="stock dump: full 256 KiB or first 64 KiB")
    ap.add_argument("--release-ms", type=int, default=5, help="release filter per key (default 5)")
    ap.add_argument("--lockout-ms", type=int, default=5, help="ignore contacts after a press (default 5)")
    ap.add_argument("--delay-cycles", type=int, default=2160,
                    help="column-release delay in 72 MHz cycles (default 2160 = 30 us)")
    ap.add_argument("--keep-replay", action="store_true",
                    help="leave Lofree's replay-last-key block in (for A/B testing only)")
    args = ap.parse_args()
    if not (1 <= args.release_ms <= 50 and 1 <= args.lockout_ms <= 50):
        sys.exit("timings out of range")
    if not (STOCK_DELAY_CYCLES < args.delay_cycles <= 7200):
        sys.exit("delay cycles out of range (145..7200)")

    stock = load_stock(args.stock)
    with tempfile.TemporaryDirectory() as tmp:
        code, stub = build_patch(args.release_ms, args.lockout_ms, args.delay_cycles, Path(tmp))

    p_off, end_off = PATCH_ADDR - FLASH, PATCH_ADDR - FLASH + len(code)
    c_off, d_off, r_off = CALL_SITE - FLASH, DELAY_SITE - FLASH, REPLAY_SITE - FLASH
    if end_off > IMAGE_SIZE:
        sys.exit("patch does not fit below 64 KiB")
    if stock[c_off:c_off + 4] != _branch32(CALL_SITE, STOCK_DEBOUNCE, True):
        sys.exit("call site does not hold the expected `bl debounce`")
    if stock[d_off:d_off + 6] != STOCK_DELAY_BYTES:
        sys.exit("delay site does not hold the expected `movs r0,#144; b.w 0x0800A464`")
    if stock[r_off:r_off + 2] != REPLAY_OLD:
        sys.exit("replay site does not hold the expected `cbz r1`")

    img = bytearray(stock)
    img[p_off:end_off] = code
    img[c_off:c_off + 4] = _branch32(CALL_SITE, PATCH_ADDR, True)
    img[d_off:d_off + 6] = _branch32(DELAY_SITE, stub, False) + THUMB_NOP
    allowed = [(p_off, end_off), (c_off, c_off + 4), (d_off, d_off + 6)]
    if not args.keep_replay:
        img[r_off:r_off + 2] = REPLAY_NEW
        allowed.append((r_off, r_off + 2))

    changed = [i for i in range(IMAGE_SIZE) if img[i] != stock[i]]
    outside = [hex(FLASH + i) for i in changed if not any(a <= i < b for a, b in allowed)]
    assert not outside, outside

    name = (f"flow2_patched_r{args.release_ms}_l{args.lockout_ms}_d{args.delay_cycles}"
            f"{'_replay' if args.keep_replay else ''}.bin")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / name
    out.write_bytes(img)
    print(f"debounce   {len(code)} bytes at {PATCH_ADDR:#010x}, called from {CALL_SITE:#010x}")
    print(f"            press after 2 scans, release after {args.release_ms} ms, "
          f"press lockout {args.lockout_ms} ms, Esc+LShift 2 s -> DFU")
    print(f"col delay  {args.delay_cycles} cycles = {args.delay_cycles / (HCLK_HZ / 1e6):.1f} us "
          f"(stock 2.0 us), stub at {stub:#010x}")
    print(f"replay fix {'NOT applied (--keep-replay)' if args.keep_replay else f'applied at {REPLAY_SITE:#010x}'}")
    print(f"{len(changed)} bytes changed, all inside the intended ranges")
    print(f"\n{out.relative_to(HERE)}\nsha256 {hashlib.sha256(img).hexdigest()}")


if __name__ == "__main__":
    main()
