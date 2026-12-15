# Agent guide: helping someone fix their Lofree keyboard

You are helping the **owner** of a Lofree keyboard (usually a Flow 2) fix typing problems in its firmware. The owner has cloned this repo and, usually, dumped their own firmware to `firmware/stock/`. Your job is to find the cause, build a fix for **their** firmware, and get it onto the keyboard without losing the way back.

The owner's keyboard is the only one they have. Every write keeps a working path back to DFU mode and to their stock firmware.

## Guardrails

These hold in every branch below.

1. **All flash access goes through `flow2.py`** (`backup`, `identify`, `flash`, `restore`). It reads back every write and restarts the keyboard only on a matching hash. Read-only `wb32-dfu-updater_cli --list` is fine. `-t` / `--toolbox-mode` stays out of every command: it can erase the whole flash.
2. **The owner approves each write.** Before any `flash` or `restore`, show them the image, its SHA-256, the changed ranges `flow2.py` prints, and what the stage proves. Pass `--yes` only after they say yes in chat for that write.
3. **The owner does the physical steps.** You cannot press keys. Ask them to enter DFU mode (Fn + Left Shift + Esc), to type tests, and to report what they see. Wait for their answer.
4. **Firmware files stay local.** `.bin` files are git-ignored. Commit scripts, patch source, docs and hashes only.
5. **Patch only firmware you have identified.** `build.py` is valid for exactly one stock hash (`3075b0fa…e39e9`). For anything else, follow the porting branch and write a port with its own hash check.
6. **Keep the DFU path working.** Any patch that touches debounce, the matrix scan or the keymap path also carries a **hatch**: a raw-matrix key hold that calls `reset_keyboard()` (see `patch/eager_debounce.c`).
7. **A failed readback means stop.** Tell the owner to leave the keyboard plugged in, then run the same `flash` again or `restore`.

## Steps

### 1. Understand the symptom

Ask the owner what goes wrong: doubled letters, lag, missed keys, stuck keys, wired or wireless. Check VIA for tap-hold keys (a tap-hold Space causes lag by design). Have them run `tools/keylog.html` (procedure in `docs/TESTING.md`) and paste or save the result.

Done when you have a measured symptom, or the owner has declined to measure.

### 2. Back up and identify

If `firmware/stock/` has no dump, ask the owner to enter DFU mode and run `python3 flow2.py backup` (it refuses to overwrite an existing dump). Then run `python3 flow2.py identify <dump>`. Ask them to copy the dump off the computer.

Done when `identify` has printed a result and the two backup reads matched.

### 3. Branch on the result

- **`KNOWN: STOCK`** → the known path. Follow the Quick start in `README.md` from step 4: `restore` once (stage 0), `build.py`, then `flash`. The default build's hash must be `f17936a1…c37a`.
- **`KNOWN: PATCHED`** → the keyboard already runs this repo's fix. Go back to step 1: the symptom has another cause.
- **`UNKNOWN`** → the porting path in `docs/PORTING.md`. Work in `ports/<hash8>/`, leaving the root `build.py` and `patch/` unchanged.
- **Empty dump or invalid vectors** → stop. Read protection may be on. Tell the owner; do not try to work around it.

### 4. Porting (UNKNOWN only)

Follow `docs/PORTING.md` sections 3–8. Before writing any patch, write down for the owner: the DFU path (`QK_BOOT` → `reset_keyboard` → `bootloader_jump`), each patch location with the stock bytes there, and why you believe each match. Use the known firmware as a map: `docs/FIRMWARE.md` has its addresses and `docs/research-log.md` has the methods.

Done when every patch location has a unique byte-pattern match, the port's build script refuses wrong input, and the emulators pass on the port (hatch fires after 2 s and not for Esc alone).

### 5. Flash in stages

Stage 0: `restore` (proves write and readback). Stage 1: the smallest change that proves the patch → write → boot cycle. Stage 2: the full fix. After each stage, the owner confirms that every key types and that Fn + Left Shift + Esc enters DFU mode; after stage 2, the hatch too.

Done when the owner confirms the checks for the final stage and the keylog test shows the symptom gone.

### 6. Share the result

Offer to prepare a pull request for this repo: the `ports/<hash8>/` folder, the stock and patched hashes added to `KNOWN` in `flow2.py`, and the before/after keylog numbers.

## Reference

| File | Use it for |
|---|---|
| `docs/FLASHING.md` | Recovery table, manual commands, what each `flow2.py` check does |
| `docs/PORTING.md` | Finding patch locations in an unknown firmware |
| `docs/FIRMWARE.md` | Addresses and functions in the known firmware |
| `docs/TESTING.md` | keylog.html procedure, emulator commands and expected results |
| `docs/research-log.md` | Full working notes: how each finding was made, dead ends |

Tools needed: `wb32-dfu-updater_cli`, `arm-none-eabi-*`, Python 3; the emulators need `unicorn` in a venv (`python3 -m venv .venv && .venv/bin/pip install -r tools/requirements.txt`). Disassemble with `arm-none-eabi-objdump -D -b binary -m arm -M force-thumb --adjust-vma=0x08000000`.
