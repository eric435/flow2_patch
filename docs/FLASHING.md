# Flashing

This page tells you how to back up, write and restore the Flow 2 firmware. It also tells you what to do when something goes wrong.

## Words used here

| Word | Meaning |
|---|---|
| **DFU mode** | The keyboard's update mode. The keyboard does not type in this mode. The computer can read and write its flash |
| **Dump** | A file that contains the flash, read from the keyboard |
| **Stock** | The firmware that Lofree put on the keyboard |
| **Image** | A file to write to the keyboard |
| **Readback** | The flash, read again after a write, to check the write |

## Why this is safe, and what can still go wrong

The chip is a Westberry WB32FQ95. Its DFU bootloader is in **mask ROM**. A flash write cannot change it.

The risk is a firmware that boots but **cannot enter DFU mode**. The normal way in is Fn + Left Shift + Esc. That key combination goes through the firmware's debounce and keymap. If a patch breaks those, the combination stops working. For this reason:

- The patch in this repo adds a second way in. **Hold Esc + Left Shift for 2 seconds.** It reads the raw key matrix, so it does not depend on debounce or the keymap.
- `flow2.py` reads back every write. It restarts the keyboard only if the readback matches the image. While the keyboard stays in DFU mode, you can always write again.

**Last resort (not tested):** like similar chips, the WB32 has a BOOT0 pin. If BOOT0 is high when the chip powers on, it starts the ROM bootloader. This needs you to open the keyboard. We have not found the BOOT0 pad on the Flow 2 board. If you find it, please open an issue.

## Rules

1. ⚠️ **Never use `-t` / `--toolbox-mode`.** It "disables read protection". On these chips that can erase the whole flash.
2. **Back up before you write anything.** Keep a copy that is not on this computer.
3. **Use wired mode.** Connect the keyboard directly to the computer, not through a hub or KVM.
4. **Do not restart the keyboard after a failed readback.** Write again, or restore stock, first.
5. **Write only the code area** (the first 64 KiB on the known firmware). Do not write over flash that you do not understand.

## Tools

```bash
brew install wb32-dfu-updater_cli
```

```bash
brew install --cask gcc-arm-embedded
```

You need `wb32-dfu-updater_cli`, the `arm-none-eabi` tools (`gcc`, `objcopy`, `nm`, `objdump`), and Python 3. `flow2.py` needs only `wb32-dfu-updater_cli` and Python 3.

## Before you start

- **Save your VIA layout** (*Save + Load → Save*). Flashing can reset it.
- Set the mode switch to **wired**.

## 1. Enter DFU mode

Press **Fn + Left Shift + Esc**. On the patched firmware, you can also hold **Esc + Left Shift for 2 seconds**. Then check:

```bash
wb32-dfu-updater_cli --list
```

It must print one `Found DFU` line.

## 2. Back up

Do this one time, before your first write.

```bash
python3 flow2.py backup
```

The script reads 256 KiB two times, to `firmware/stock/flow2_full.bin` and `flow2_full_check.bin`. It stops if the two files are different. It will not overwrite an existing backup. Then it identifies the firmware (step 3).

## 3. Identify

```bash
python3 flow2.py identify firmware/stock/flow2_full.bin
```

| Result | Do this |
|---|---|
| `KNOWN: STOCK` | Continue with step 4 |
| `KNOWN: PATCHED` | This keyboard already runs the patch. If you need stock, use a backup from before |
| `UNKNOWN` | Stop. Read [PORTING.md](PORTING.md) |
| `WARNING the dump is empty` | Read protection may be on. Stop. **Do not use `-t`** |

## 4. Test the write path (recommended)

Write your own stock code back, with no changes. This proves that write and readback work on your computer before you write a change.

```bash
python3 flow2.py restore --stock firmware/stock/flow2_full.bin
```

## 5. Build

```bash
python3 build.py --stock firmware/stock/flow2_full.bin
```

The script checks the stock hash, the bytes at each patch location, and that nothing changes outside those locations. The default output is `firmware/builds/flow2_patched_r5_l5_d2160.bin`, SHA-256 `f17936a1…c37a`.

## 6. Flash

Enter DFU mode again. Then:

```bash
python3 flow2.py flash firmware/builds/flow2_patched_r5_l5_d2160.bin --stock firmware/stock/flow2_full.bin
```

The script:

1. Checks that the image has a valid stack pointer and reset address.
2. Compares the image with your stock dump, and shows each changed byte range.
3. Checks that exactly one DFU device is connected.
4. Asks you to type `flash`.
5. Writes the image, then reads it back.
6. Restarts the keyboard **only** if the readback matches.

## 7. Check

1. Every key types, including the right-hand columns and the bottom row.
2. **Fn + Left Shift + Esc** enters DFU mode (`--list` finds it). Then run `wb32-dfu-updater_cli --reset`.
3. **Esc + Left Shift held 2 seconds** enters DFU mode. Then run `--reset`.
4. Optional: run [tools/keylog.html](../tools/keylog.html). See [TESTING.md](TESTING.md).

## Go back to stock

Enter DFU mode. Then:

```bash
python3 flow2.py restore --stock firmware/stock/flow2_full.bin
```

## When something goes wrong

| What you see | Do this |
|---|---|
| `no keyboard in DFU mode` | Set the switch to wired. Connect directly. Press Fn + Left Shift + Esc again |
| `the two dumps differ` | Use a different cable or port. Do `backup` again. Do not write anything |
| `the readback does NOT match` | Do not unplug. The keyboard is still in DFU mode. Run the same command again. If it fails again, run `restore` |
| The keyboard boots but does not type | Hold Esc + Left Shift for 2 seconds, then run `restore` |
| No key combination enters DFU mode | Unplug, wait 10 seconds, plug in, try both combinations again. Then see "Last resort" above |
| VIA layout is gone | Load the layout that you saved in VIA |

## Manual commands

`flow2.py` runs these commands for you. Use them only if you know why.

```bash
wb32-dfu-updater_cli --list
wb32-dfu-updater_cli --upload dump.bin --upload-size 262144
wb32-dfu-updater_cli --dfuse-address 0x08000000 --download image.bin
wb32-dfu-updater_cli --upload readback.bin --upload-size 65536
shasum -a 256 readback.bin image.bin
wb32-dfu-updater_cli --reset
```

- Use 262144 (256 KiB) for a full dump. `256000` cuts off the end without an error.
- The tool does not check what it wrote. Always compare the readback hash before `--reset`.
