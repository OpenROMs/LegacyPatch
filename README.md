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
PlayStation scene, APS/DPS from the A-Patch era, EBP from EarthBound, BSP from
Pokémon Prism, plus the Game Genie codes printed in magazines. Most of them are described only by the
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
| BSP | `.bsp` | 0.6.0 | Scripted patcher: a bytecode VM with variables, a stack, embedded IPS and nested BSPs |

Detection uses the patch's magic bytes, so a file called `hack.dat` is still
recognised. The extension only matters twice: `.ebp` selects EarthBound
preparation (EBP and IPS share the `PATCH` magic), and `.ips32` disambiguates a
patch that carries the `IPS32` magic.

### BSP

BSP is not a diff — it is a small program that edits the ROM. The format was
written for Pokémon Prism, released into the public domain with a compiler, a
reference patcher and a full specification
([`aaaaaa123456789/bsp`](https://github.com/aaaaaa123456789/bsp), specification
0.6.0), and is also used by Polished Crystal.

The machine has 256 word variables, a stack, a message buffer, a file buffer
initialised with the ROM and a file pointer that can be *locked* so writes stop
advancing it. Instructions cover arithmetic, 64-bit multiply/accumulate,
shifts/rotates, conditionals, call/return, SHA-1 verification of the whole
image, fills, XOR streams, embedded IPS patches and nested BSPs that share the
file buffer with their parent.

There is **no header and no magic number**: the whole file is bytecode and
execution starts at address 0. The format is therefore identified by its
extension (or `--format bsp`); a BPS patch renamed to `.bsp` still lands on the
BPS applier because magic numbers are tried first.

Two instructions need a decision from the host. Messages from `print` and the
message buffer are printed as they arrive and also returned in `--json` under
`messages`. `menu` needs an answer:

```bash
# a patch that offers three options: pick the second, then the first
legacypatch apply --rom crystal.gbc --patch prism.bsp --menu 1 --menu 0 -o prism.gbc
```

A menu with a single option is answered automatically — there is nothing to
choose. A menu with several options and no `--menu` left is an error that lists
the options instead of guessing, because a wrong answer silently produces the
wrong ROM.

`exit 0` means success and the edited image is written; any other status is
reported as a failure and nothing is written.

The implementation is checked against the reference patcher: nine scripts
covering arithmetic, bulk data, shifts, 64-bit maths, the stack, SHA-1, embedded
IPS, nested BSPs and resizing produce byte-identical output under
`bsppatch.js` and under this machine.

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
  "version": "1.1.0",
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

These names appear in old patch archives and in format lists. Each was chased to
its source; none of them has a published specification, a reference
implementation or a downloadable sample that could be dissected, so
implementing them would mean inventing a format. LegacyPatch detects them and
explains the situation instead of writing garbage into a ROM.

| Extension | Finding |
| --- | --- |
| `.spatch` | **Not a container.** SPATCH is a Windows tool (`SPATCH.exe` 1.4, 2003) by Stealth that creates and applies *IPS* patches, with an optional "extra data" set for targets larger than the source. Its own strings say `IPS Patches (*.ips)`, `PATCH`, and "The extra data can be stored within the IPS patch, and although most patchers support this, some don't". So a SPATCH patch is a plain IPS file and applies here already: the extra data is ordinary IPS records past the source length, which this applier zero-extends into. Only the tool's *separate* extra-data file has no documented layout — and that file is not a patch on its own. Requested in [RomPatcher.js #42](https://github.com/marcrobledo/RomPatcher.js/issues/42); still unimplemented upstream. |
| `.fst` | **No format.** [UniPatcher discussion #57](https://github.com/btimofeev/UniPatcher/discussions/57) is a request from an Android user ("Because forest patcher is for pc I can't use that"); the maintainer replied "I hear about it for the first time. Where can I download this patcher and patches?" and the only follow-up names an English translation of *Animal Crossing e+* made with Forest Patcher. No specification, no sample, no link. |
| `.xpc` | **Nothing to go on.** [UniPatcher discussion #3](https://github.com/btimofeev/UniPatcher/discussions/3) has the title "Support XPC patches" and no body, no comments and no links. |
| `.nmp` | **Nothing to go on.** [UniPatcher discussion #2](https://github.com/btimofeev/UniPatcher/discussions/2) has the title "Support NMP format" and no body, no comments and no links. |
| `.cp` | **Cheat Patcher, undocumented.** [UniPatcher #69](https://github.com/btimofeev/UniPatcher/issues/69) reports the *Super Mario Bros Liquid* hack (romhacking.net/hacks/6095) and states ".cp means Cheat Patcher"; the maintainer answered "Patches in this format are not yet supported." No layout, no sample, and the hack page it points at is read-only. |
| `.so` | **SolidPatcher's private format.** [UniPatcher discussion #113](https://github.com/btimofeev/UniPatcher/discussions/113) says "SolidPatcher own format" and links a [Romhack Plaza translation](https://romhackplaza.org/translations/twilight-syndrome-kyuumei-hen-english-russian-fan-patch-english-russian-translation-playstation) whose instructions are "Using Solid Patcher v1.1" with the *original* game's hashes. The patch is only distributed through that closed-source tool, so there is nothing to read and no sample to dissect. A `.so` extension is also an ELF shared object, which is not a patch. |

For the record, BSP — the one format in this group that *did* have a public
specification — was requested in
[RomPatcher.js #38](https://github.com/marcrobledo/RomPatcher.js/issues/38),
where the answer pointed at the public-domain spec and reference patcher; it is
implemented here as of 1.1.0. RomPatcher.js itself still supports neither BSP
nor SPATCH.

`legacypatch formats --json` lists the same information programmatically, and
`legacypatch info --json` with no inputs returns it as part of the capability
report, so a host can ask what this build supports without naming a file.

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
* BSP: the public-domain specification, compiler and reference patcher at
  [`aaaaaa123456789/bsp`](https://github.com/aaaaaa123456789/bsp); the machine
  here was written from `specification.md` 0.6.0 and diffed against
  `bsppatch.js`.
* Game Genie: FCEUX, Snes9x, VisualBoyAdvance-M, picodrive.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
