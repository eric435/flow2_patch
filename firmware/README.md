Local only. Git ignores every `.bin` file.

- `stock/` holds your own dumps. `python3 flow2.py backup` writes `flow2_full.bin` (256 KiB) and `flow2_full_check.bin` (the second read, for comparison). Keep a copy of `flow2_full.bin` that is not on this computer.
- `builds/` holds images that `build.py` writes.
