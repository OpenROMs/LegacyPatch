# LegacyPatch

Apply the ROM patch formats that modern tools have forgotten, and bake Game
Genie codes straight into a ROM image. Pure Python 3.10+, standard library only:
one bundle runs unchanged on Windows, Linux and macOS, with no compiled
extensions and no `pip install`.

```
legacypatch apply --rom game.sfc --patch hack.bps --out game-hack.sfc
legacypatch game-genie --rom game.nes --codes "SXIOPO GOSSIP" --out game-lives.nes
legacypatch info --rom game.sfc --patch hack.bps --json
```

## Why another patcher

The formats in this toolkit are the ones that keep turning up in old hack
archives: IPS from the 1990s, BPS and UPS from byuu's *beat*, PPF from the
PlayStation scene, APS/DPS from the A-Patch era, EBP from EarthBound, plus the
Game Genie codes printed in magazines. Most of them are described only by the
source code of one emulator or one dead utility, so each implementation here is
transcribed from a named reference and tested against synthetic fixtures built
from that same description — never from guesswork.

**Formats whose specification could not be verified are refused, not guessed.**
A patcher that "tries its best" on an unknown container silently corrupts a ROM;
this one stops and says why (see [Not implemented](#not-implemented)).

## Supported formats

| Format | Extensions | Versions | Notes |
| --- | --- | --- | --- |
| IPS | `.ips` | IPS | 3-byte offsets, RLE records, `EOF` truncation record |
| IPS32 | `.ips32` | IPS32 | 4-byte offsets and the `EEOF` terminator; the documented "extended IPS" container |
| BPS | `.bps` | BPS1 | All four action types, metadata, source/target/patch CRC-32 |
| UPS | `.ups` | UPS1 | XOR stream; bidirectional (apply twice to undo) |
| APS | `.aps` | GBA (`APS1`), N64 (`APS10`) | 64 KiB CRC-16 blocks, or the N64 record/RLE stream |
| PPF | `.ppf` | 1.0, 2.0, 3.0 | 8-byte offsets, block check, undo data, `file_id.diz` trailer |
| DPS | `.dps` | revision 1 | Explicit copy and literal records |
| EBP | `.ebp` | EarthBound IPS | Prepares the canonical 3 MiB EarthBound ROM, then applies IPS |

Detection uses the patch's magic bytes, so a file called `hack.dat` is still
recognised. The extension only matters twice: `.ebp` selects EarthBound
preparation (EBP and IPS share the `PATCH` magic), and `.ips32` disambiguates a
patch that carries the `IPS32` magic.

### Game Genie

| System | Code shape | Decoder reference |
| --- | --- | --- |
| NES | 6 or 8 letters from `APZLGITYEOXUKSVN` | FCEUX `src/cheat.cpp` |
| SNES | 8 digits, usually `XXXX-XXXX`, over `DF4709156BC8A23E` | Snes9x `cheats2.cpp` |
| Game Boy | 9 digits, `XXX-XXX-XXX` | VisualBoyAdvance-M `gbCheats.cpp` |
| Mega Drive / Genesis | 8 characters from `ABCDEFGHJKLMNPRSTVWXYZ0123456789`, or `AAAAAA:DDDD` | picodrive `pico/patch.c` |

Codes are written into the ROM image as bytes, which is what a flash cart or an
emulator without a cheat engine needs:

* NES codes map into the PRG area, after the iNES header.
* SNES codes go through LoROM, HiROM or ExHiROM, detected from the internal
  header (`--mapping` overrides). Codes that name WRAM (`$7E0000`/`$7F0000`)
  are RAM cheats and are refused, because there is no ROM byte to change.
* Game Boy codes use the bank digit: `F` for the fixed bank, `B` for the
  switchable one. The checksum digit is ignored, as documented.
* Mega Drive codes give a 24-bit address and a 16-bit value. Addresses in
  RAM/IO space (`$800000` and up) are refused.
* 8-character NES and 9-digit Game Boy codes carry a compare byte. When the ROM
  byte differs, the code is reported as `skipped` and nothing is written — the
  code would have had no effect in an emulator either.

## Install

Nothing to install:

```bash
python -m legacypatch --version
```

Or, for a `legacypatch` command on the PATH:

```bash
python -m pip install .
```

## Usage

### Apply a patch

```bash
legacypatch apply --rom game.sfc --patch hack.bps --out game-hack.sfc
legacypatch apply game.sfc hack.ips          # positional form, writes game.patched.sfc
legacypatch apply game.sfc hack.ips --dry-run  # validate, write nothing
legacypatch apply game.sfc hack.bps --ignore-checksum
legacypatch apply game.sfc mystery.bin --format ips
```

Checksum-carrying formats (BPS, UPS, PPF 2/3, APS, DPS, EBP) verify that the ROM
is the one the patch was built for. A mismatch is an error, and
`--ignore-checksum` forces the patch through.

### Apply Game Genie codes

```bash
legacypatch game-genie --rom game.nes --code SXIOPO --code GOSSIP --out game.nes
legacypatch game-genie game.gb --codes "00A-17B-E66, 01A-17B-E66"
legacypatch game-genie --rom game.sfc --codes-file codes.txt --mapping lorom
```

`--codes` accepts any mix of spaces, commas and newlines. `--codes-file` accepts
one code per line with `#` or `;` comments. The system is taken from the ROM
header; if the header is not conclusive, pass `--system nes|snes|gb|genesis`.

### Describe a ROM or a patch

```bash
legacypatch info --rom game.sfc --patch hack.bps
legacypatch info --rom game.sfc --patch hack.bps --json
legacypatch formats
legacypatch formats --json
```

`info --json` is the machine-readable form used by the OpenROM plugin:

```json
{
  "tool": "legacypatch",
  "version": "1.0.0",
  "command": "info",
  "rom": {
    "path": "game.sfc",
    "system": { "name": "snes", "header_size": 0, "mapping": "lorom" },
    "size": 524288,
    "crc32": "1a2b3c4d",
    "md5": "…",
    "sha1": "…",
    "sha256": "…"
  },
  "patch": {
    "path": "hack.bps",
    "format": "BPS",
    "records": 42,
    "target_size": 524288,
    "min_offset": 16,
    "max_offset": 524000,
    "metadata": { "source_crc32": "1a2b3c4d", "target_crc32": "…" }
  },
  "formats": { "supported": [ … ], "unsupported": [ … ] }
}
```

Exit codes: `0` success, `1` failure (with a message on stderr, or an `ok: false`
JSON object), `2` bad usage.

## Not implemented

These names appear in old patch archives and in format lists. None of them has a
published specification, a reference implementation or a documented sample file,
so implementing them would mean inventing a format. LegacyPatch detects them and
explains the situation instead of writing garbage into a ROM.

| Extension | Status |
| --- | --- |
| `.spatch` | No public specification exists. The documented extended-IPS container is **IPS32**, which this tool supports — an IPS32 patch applies under `.ips32` or by its magic. |
| `.bsp` | Pokémon Prism's container. The project shipped a closed patcher and never published the layout. If the file is a BPS patch renamed to `.bsp`, the `BPS1` magic is detected and it applies normally. |
| `.fst` | Forest Patcher: no public specification. The name also refers to Nintendo file-system tables, which are not patches. |
| `.xpc` | No public specification as a ROM patch format. |
| `.nmp` | No public specification as a ROM patch format. |
| `.cp`, `.so` | Not ROM patch containers at all (C++ modules and ELF shared objects use these names). |

`legacypatch formats --json` lists the same information programmatically.

## Using it as an OpenROM plugin

OpenROM Core ships a Python runtime, so the plugin bundle is this package plus a
launcher:

```
legacypatch.py          # entrypoint: python legacypatch.py <command> ...
legacypatch/            # the package
```

The two actions the plugin exposes map onto the CLI:

| Action | Command |
| --- | --- |
| Apply a legacy patch | `legacypatch.py apply --rom <rom> --patch <patch> --out <out>` |
| Game Genie coder | `legacypatch.py game-genie --rom <rom> --codes <codes> --system <system> --out <out>` |

Both write a new image; the source ROM is never modified in place.

## Development

```bash
python -m pip install pytest
python -m pytest tests -q
```

The tests build every patch by hand from its published layout
(`tests/fixtures.py`), so a passing run means the appliers agree with the
specification, not just with themselves. BPS and UPS fixtures are real encoders,
which exercises all four BPS action types and the UPS XOR stream in both
directions. CI runs the suite on Windows, Linux and macOS for Python 3.10, 3.12
and 3.13, and fails if the built wheel declares a runtime dependency.

## References

* IPS / IPS32: Lunar IPS, Floating IPS, and UniPatcher's `IPS.kt` (GPL-3.0).
* BPS / UPS: byuu's *beat* format specifications; RomPatcher.js (MIT).
* APS (GBA/N64), DPS, PPF, EBP: UniPatcher (GPL-3.0), EBPatcher by Marc Gagné.
* Game Genie: FCEUX, Snes9x, VisualBoyAdvance-M, picodrive.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
