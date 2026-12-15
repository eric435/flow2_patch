# Testing

Two kinds of evidence: the real firmware code run in an emulator, and key timings measured on the keyboard.

## On the keyboard: `tools/keylog.html`

Open it in a Chromium browser. It needs no permissions and records key events with sub-millisecond timestamps. Set **Label** to the firmware you're testing.

**Key pair test:** press two keys together (for example i+o) about 30–50 times, pausing between tries. Any key pressed twice within one try is flagged, along with how long it was "released" for and what the other key was doing.

| Firmware | i+o tries with a doubled `i` |
|---|---|
| Patched, without the replay fix | 13 / 36 (36%). Every one was `I↓ 0 · I↑ ~1 · I↓ ~2 · O↓ ~3 ms` |
| Patched (default build) | 0 |
| Another keyboard, as a baseline | 0 (24/24 even counts) |

**Typing lag test:** type real sentences for a minute or two. Key presses that arrive less than 3 ms apart are listed as **bursts**. People can't type separate keys that fast, so a burst means something held keys back and released them together. Handler and frame delay show Mac-side lag.

| Setup | Presses | Bunched | Bursts |
|---|---|---|---|
| Space set to tap-hold in VIA | 255 | 27 (10.6%) | 26, all Space + the next letter |
| Space set to plain `KC_SPC` | 218 | 0 | 0 |

## In the emulator

Needs Unicorn: `python3 -m venv .venv && .venv/bin/pip install -r tools/requirements.txt`. The tools use the addresses of the known firmware only. For another firmware, see [PORTING.md](PORTING.md) section 7.

```bash
.venv/bin/python tools/emulate_debounce.py firmware/stock/flow2_full.bin firmware/builds/flow2_patched_r5_l5_d2160.bin
.venv/bin/python tools/emulate_keypipeline.py firmware/stock/flow2_full.bin firmware/builds/flow2_patched_r5_l5_d2160.bin
.venv/bin/python tools/audit_memory.py firmware/builds/flow2_patched_r5_l5_d2160.bin
```

| Tool | What it runs | What it shows |
|---|---|---|
| `emulate_debounce.py` | The image's own debounce, with simulated bounce, dropouts, glitches and rolls | Press counts and latency. It also checks a patched image against the expected behaviour and exits non-zero on a failure |
| `emulate_keypipeline.py` | The real `matrix_task` → `action_exec` → USB report path | Every report sent. Stock: `[I] [] [I] [I,O]` for i+o in one scan. Patched: `[I] [I,O]` |
| `audit_memory.py` | The patched debounce under random mashing | Every memory access is inside the patch's allowed regions |

Output for the default build is in [results/](results/). Highlights (0.5 ms scan):

| Scenario | Stock | Patched |
|---|---|---|
| Clean tap, press latency | 5.0 ms | 0.5 ms |
| 5-key fast roll, press latency | 17, 14, 11, 8, 5 ms | 0.5 ms each |
| Release latency | 5.0 ms | 5.0 ms |
| One-scan glitch / phantom | 0 presses | 0 presses |
| Held key drops out for 6 ms | 2 presses | 2 presses (build with `--release-ms 8` to filter this) |
| Esc+LShift held 2.5 s | – | DFU at 2010 ms |

Limits: the emulator doesn't model the electrical matrix scan, so it can't show the effect of the 30 µs column delay. Only testing on the keyboard can.
