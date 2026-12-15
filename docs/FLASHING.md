# Flashing

The WB32's bootloader is in mask ROM, so a bad image can't remove it. What *can* break is the way into DFU, which goes through the keymap and the debounce. That's why the patch adds a second way in (Esc + LShift held 2 s) and why every write is read back and checked.

## Tools

```bash
brew install wb32-dfu-updater_cli
brew install --cask gcc-arm-embedded      # Arm GNU toolchain (arm-none-eabi-*)
```

You need `wb32-dfu-updater_cli`, `arm-none-eabi-gcc` / `objcopy` / `nm` / `objdump`, and Python 3.

⚠️ **Never use `-t` / `--toolbox-mode`.** It "disables read protection", which on these chips means erasing the whole flash.

## Before you start

- **Export your VIA layout** (*Save + Load → Save*). Flashing may reset it.
- Use **wired mode**, plugged straight into the computer, not through a hub or KVM.

## 1. Enter DFU

Press **Fn + Left Shift + Esc**. On the patched firmware, holding **Esc + Left Shift for 2 s** also works. Check that it's there:

```bash
wb32-dfu-updater_cli --list
```

## 2. Back up the stock firmware

Do this once, before your first flash. Dump it twice and compare:

```bash
wb32-dfu-updater_cli --upload firmware/stock/flow2_full.bin   --upload-size 262144
wb32-dfu-updater_cli --upload firmware/stock/flow2_full_b.bin --upload-size 262144
shasum -a 256 firmware/stock/flow2_full*.bin
```

Both must be identical. To check the firmware version, hash the first 64 KiB: `head -c 65536 firmware/stock/flow2_full.bin | shasum -a 256` must be `3075b0fa…e39e9`. The full-dump hash differs between keyboards, because the flash above 64 KiB can hold VIA settings. Use 262144 exactly: 256000 silently cuts off the end. Keep a copy somewhere other than this machine.

To make the 64 KiB stock image you'd flash to go back to stock:

```bash
head -c 65536 firmware/stock/flow2_full.bin > firmware/stock/flow2_stock_64k.bin   # 3075b0fa…e39e9
```

## 3. Build

```bash
python3 build.py --stock firmware/stock/flow2_full.bin
```

It checks the input hash, the bytes at every patch site, and that nothing changes outside them. The default output is `firmware/builds/flow2_patched_r5_l5_d2160.bin`, SHA-256 `f17936a1…c37a`.

## 4. Flash, read back, restart

```bash
wb32-dfu-updater_cli --dfuse-address 0x08000000 --download firmware/builds/flow2_patched_r5_l5_d2160.bin
wb32-dfu-updater_cli --upload readback.bin --upload-size 65536 && shasum -a 256 readback.bin
```

**The hash must match the build's.** If it doesn't, don't reset: write it again, or flash the stock image. Once it matches:

```bash
wb32-dfu-updater_cli --reset
```

## 5. Check

1. Every key types, including the right-hand columns and the bottom row.
2. **Fn + LShift + Esc** enters DFU (`--list`), then `--reset`.
3. **Esc + LShift held 2 s** enters DFU, then `--reset`.
4. Optional: run [tools/keylog.html](../tools/keylog.html) (see [TESTING.md](TESTING.md)).

## Going back to stock

Enter DFU, then flash `firmware/stock/flow2_stock_64k.bin` the same way and read it back (`3075b0fa…e39e9`). Only the first 64 KiB holds code, so that's all that needs writing.
