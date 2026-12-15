#!/usr/bin/env python3
"""Safe helper for the Lofree Flow 2: back up, identify, flash and restore firmware.

Every write goes through the same checks:
  - exactly one keyboard in DFU mode,
  - the image is compared with your own stock dump, and every changed byte
    range is shown,
  - the vector table must stay valid,
  - you type "flash" to confirm (or pass --yes),
  - the flash is read back and its hash compared before the keyboard restarts.

It never passes -t / --toolbox-mode to wb32-dfu-updater_cli. That mode can
erase the whole flash.

Commands:
  python3 flow2.py backup                    dump the keyboard twice and compare
  python3 flow2.py identify DUMP             say what firmware a dump holds
  python3 flow2.py flash IMAGE --stock DUMP  write an image, read it back, restart
  python3 flow2.py restore --stock DUMP      write your stock code back
"""
import argparse
import hashlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STOCK_DIR = HERE / "firmware" / "stock"
TOOL = "wb32-dfu-updater_cli"

FLASH = 0x08000000
DUMP_SIZE = 262144        # read 256 KiB. Do not use 256000: it cuts off the end.
CODE_SIZE = 65536         # on the known firmware all code is in the first 64 KiB
PAGE = 256                # WB32FQ95 flash page

# First-64-KiB SHA-256 of images we know. Add new ones only after they are tested.
KNOWN = {
    "3075b0fa60066ea0000c27b828c2796d2cba8600e3efd90039ab4c50c81e39e9":
        "STOCK  Flow 2 full-size (100 keys), the firmware this repo was made for",
    "f17936a1fc83a016aaa6294eb7e20290a45096f6e46c9203b5b68e882936c37a":
        "PATCHED  this repo's default build (r5 l5 d2160) of the stock above",
}
KNOWN_STOCK = "3075b0fa60066ea0000c27b828c2796d2cba8600e3efd90039ab4c50c81e39e9"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def stop(msg: str) -> None:
    sys.exit(f"\nSTOP: {msg}")


# --------------------------------------------------------------------------- DFU

def need_tool() -> None:
    if not shutil.which(TOOL):
        stop(f"{TOOL} is not installed. macOS: brew install {TOOL}")


def run_tool(*args: str) -> subprocess.CompletedProcess:
    assert not any(a in ("-t", "--toolbox-mode") for a in args)   # never
    return subprocess.run([TOOL, *args], capture_output=True, text=True)


def need_one_device() -> None:
    need_tool()
    out = run_tool("--list").stdout
    found = [l for l in out.splitlines() if l.startswith("Found DFU")]
    if not found:
        stop("no keyboard in DFU mode.\n"
             "  1. Set the keyboard's mode switch to wired and plug it straight into the computer.\n"
             "  2. Press Fn + Left Shift + Esc. The keyboard stops typing.\n"
             "  3. Run this command again.")
    if len(found) > 1:
        stop("more than one DFU device is connected. Unplug all but the keyboard.")
    print(found[0].strip())


def upload(path: Path, size: int) -> bytes:
    r = run_tool("--upload", str(path), "--upload-size", str(size))
    if r.returncode != 0 or not path.exists():
        stop(f"reading the flash failed:\n{r.stdout}{r.stderr}")
    data = path.read_bytes()
    if len(data) != size:
        stop(f"read {len(data)} bytes, expected {size}")
    return data


# ---------------------------------------------------------------------- analysis

def code_end(data: bytes) -> int:
    """Offset after the last byte that is not 0x00 or 0xFF (erased flash)."""
    for i in range(len(data) - 1, -1, -1):
        if data[i] not in (0x00, 0xFF):
            return i + 1
    return 0


def vector_problems(img: bytes) -> list[str]:
    sp, reset = struct.unpack_from("<II", img, 0)
    bad = []
    if not (0x20000000 < sp <= 0x20040000 and sp % 4 == 0):
        bad.append(f"initial stack pointer {sp:#010x} is not in RAM")
    if not (reset & 1 and FLASH <= reset < FLASH + len(img)):
        bad.append(f"reset vector {reset:#010x} is not a Thumb address inside the image")
    return bad


def report(path: Path) -> bytes:
    data = path.read_bytes()
    if len(data) < 1024:
        stop(f"{path} is only {len(data)} bytes")
    first = data[:CODE_SIZE]
    end = code_end(data)
    sp, reset = struct.unpack_from("<II", data, 0)
    print(f"file          {path}  ({len(data)} bytes)")
    print(f"sha256 (all)  {sha(data)}")
    print(f"sha256 64 KiB {sha(first)}")
    print(f"vectors       stack {sp:#010x}, reset {reset:#010x}")
    print(f"code ends at  {FLASH + end:#010x}" +
          ("  (inside the first 64 KiB)" if end <= CODE_SIZE else "  (PAST 64 KiB: check before flashing)"))
    for p in vector_problems(data):
        print(f"WARNING       {p}")
    if not any(b not in (0, 0xFF) for b in data):
        print("WARNING       the dump is empty. Read protection may be on. Do not use -t.")
    hints = []
    if b"\x8d\x38\x27\x00" in data:
        hints.append("USB ID 388d:0027 (Lofree Flow 2)")
    if b"\x06\x60\xff\x09\x61" in data:
        hints.append("VIA raw HID (QMK)")
    if b"\xef\xbe\xad\xde" in data:
        hints.append("QMK bootloader_jump magic 0xDEADBEEF")
    print(f"looks like    {', '.join(hints) if hints else 'nothing recognised'}")
    known = KNOWN.get(sha(first))
    print()
    if known:
        print(f"KNOWN: {known}")
        if sha(first) == KNOWN_STOCK:
            print("Next: python3 build.py --stock", path)
    else:
        print("UNKNOWN firmware. build.py will refuse it, which is correct: its addresses\n"
              "are only valid for the known stock firmware. To fix this firmware, read\n"
              "docs/PORTING.md (or give this repo and the dump to your coding agent: it\n"
              "starts at AGENTS.md).")
    return data


# ------------------------------------------------------------------------ write

def diff_ranges(a: bytes, b: bytes, gap: int = 8) -> list[tuple[int, int]]:
    """Changed byte ranges [start, end). Ranges closer than `gap` bytes are merged."""
    out: list[list[int]] = []
    for i in (i for i in range(len(a)) if a[i] != b[i]):
        if out and i - out[-1][1] < gap:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return [(s, e) for s, e in out]


def write_image(image: bytes, stock: bytes, label: str, yes: bool, allow_vectors: bool) -> None:
    if len(image) == 0 or len(image) % PAGE:
        stop(f"the image size ({len(image)}) must be a multiple of {PAGE} bytes")
    if len(image) > len(stock):
        stop("the image is larger than the stock dump; dump more of the flash first")
    if len(image) > CODE_SIZE:
        print(f"NOTE: the image is larger than 64 KiB ({len(image)} bytes).")
    problems = vector_problems(image)
    if problems:
        stop("the image would not boot:\n  " + "\n  ".join(problems))
    base = stock[:len(image)]
    if image[:8] != base[:8] and not allow_vectors:
        stop("the image changes the stack pointer or reset vector. A mistake here stops the\n"
             "keyboard from booting. Pass --allow-vector-change only if you are sure.")
    ranges = diff_ranges(base, image)
    changed = sum(1 for x, y in zip(base, image) if x != y)

    print(f"\n{label}")
    print(f"  image     {len(image)} bytes, sha256 {sha(image)}")
    print(f"  known as  {KNOWN.get(sha(image[:CODE_SIZE]), 'not a known image (untested)')}")
    if not ranges:
        print("  changes   none: this is your stock code")
    else:
        print(f"  changes   {changed} bytes in {len(ranges)} ranges vs your stock dump:")
        for a, b in ranges[:20]:
            print(f"            {FLASH + a:#010x}-{FLASH + b:#010x}  ({b - a} bytes)")
        if len(ranges) > 20:
            print(f"            ... and {len(ranges) - 20} more")
    print(f"  writes    {FLASH:#010x}-{FLASH + len(image):#010x}. Flash above it is not touched.")

    need_one_device()
    if not yes:
        if not sys.stdin.isatty():
            stop("no terminal to confirm in. Pass --yes only after the owner has agreed.")
        if input('\nType "flash" to write this image: ').strip() != "flash":
            stop("not confirmed. Nothing was written.")

    with tempfile.TemporaryDirectory() as tmp:
        img_path, rb_path = Path(tmp) / "image.bin", Path(tmp) / "readback.bin"
        img_path.write_bytes(image)
        print("\nwriting ...")
        r = run_tool("--dfuse-address", f"{FLASH:#010x}", "--download", str(img_path))
        print(r.stdout.strip()[-400:])
        print("reading back ...")
        rb = upload(rb_path, len(image))

    if rb != image:
        bad = diff_ranges(image, rb)
        stop("the readback does NOT match. The keyboard was NOT restarted.\n"
             f"  first difference at {FLASH + bad[0][0]:#010x}.\n"
             "  Keep the keyboard plugged in and in DFU mode. Then:\n"
             "    - run the same command again, or\n"
             "    - write your stock code back: python3 flow2.py restore --stock <your dump>")
    print(f"readback matches: sha256 {sha(rb)}")
    run_tool("--reset")
    print("keyboard restarted. Check that every key types, then check the way back into\n"
          "DFU mode (Fn + Left Shift + Esc) before you do anything else.")


# --------------------------------------------------------------------- commands

def cmd_backup(args) -> None:
    STOCK_DIR.mkdir(parents=True, exist_ok=True)
    a, b = STOCK_DIR / f"{args.name}.bin", STOCK_DIR / f"{args.name}_check.bin"
    for p in (a, b):
        if p.exists():
            stop(f"{p} already exists. It may be your only stock backup: move it, or pass --name.")
    need_one_device()
    print(f"reading {DUMP_SIZE} bytes, twice ...")
    da, db = upload(a, DUMP_SIZE), upload(b, DUMP_SIZE)
    if da != db:
        stop("the two dumps differ. Do not flash anything. Check the cable and try again.")
    print(f"both dumps match.\n")
    report(a)
    print(f"\nCopy {a.name} to somewhere safe (not only this computer).\n"
          "Then restart the keyboard: wb32-dfu-updater_cli --reset")


def cmd_identify(args) -> None:
    report(args.dump)


def load_stock(path: Path) -> bytes:
    stock = path.read_bytes()
    if vector_problems(stock):
        stop(f"{path} does not look like a firmware dump: " + "; ".join(vector_problems(stock)))
    return stock


def cmd_flash(args) -> None:
    stock = load_stock(args.stock)
    write_image(args.image.read_bytes(), stock, f"FLASH {args.image}", args.yes,
                args.allow_vector_change)


def cmd_restore(args) -> None:
    stock = load_stock(args.stock)
    size = -(-code_end(stock) // CODE_SIZE) * CODE_SIZE
    write_image(stock[:size], stock, f"RESTORE stock code from {args.stock}", args.yes, False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("Commands:")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("backup", help="dump the keyboard twice, compare, identify")
    p.add_argument("--name", default="flow2_full", help="file name in firmware/stock/ (no .bin)")
    p.set_defaults(fn=cmd_backup)
    p = sub.add_parser("identify", help="say what firmware a dump holds")
    p.add_argument("dump", type=Path)
    p.set_defaults(fn=cmd_identify)
    for name, fn in (("flash", cmd_flash), ("restore", cmd_restore)):
        p = sub.add_parser(name, help=f"{name}, read back, restart only if it matches")
        if name == "flash":
            p.add_argument("image", type=Path)
            p.add_argument("--allow-vector-change", action="store_true")
        p.add_argument("--stock", type=Path, required=True, help="your own stock dump")
        p.add_argument("--yes", action="store_true",
                       help="skip the typed confirmation (only after the owner agreed)")
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
