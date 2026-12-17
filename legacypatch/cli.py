"""The ``legacypatch`` command line.

Three commands cover the whole toolkit:

``apply``
    Apply a patch file to a ROM. The format comes from the patch's magic bytes,
    so the file can be called anything.

``game-genie``
    Decode Game Genie (or Mega Drive hex) codes and write the values into the
    ROM image.

``info``
    Describe a ROM and/or a patch. ``--json`` emits a machine-readable report,
    which is what the OpenROM plugin uses.

Every command accepts ``--json`` so a GUI can render the same data the text
output shows, and every command refuses to guess: an unknown or undocumented
format is an error with an explanation, never a best-effort write.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .codes.gamegenie import SYSTEMS, CodeResult, apply_codes, decode
from .errors import CodeFormatError, LegacyPatchError
from .formats import detect, inspect as inspect_patch, supported_table, unsupported_table
from .formats.base import PatchSummary
from .rom import Rom, detect_system


def _read(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise LegacyPatchError(f"cannot read {path}: {exc.strerror}") from exc


def _default_output(rom_path: str, suffix: str) -> str:
    path = Path(rom_path)
    return str(path.with_name(f"{path.stem}{suffix}{path.suffix}"))


def _write(path: str, data: bytes) -> None:
    try:
        Path(path).write_bytes(data)
    except OSError as exc:
        raise LegacyPatchError(f"cannot write {path}: {exc.strerror}") from exc


def _print_json(payload: dict) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=False)
    sys.stdout.write("\n")


def _human_size(size: int) -> str:
    return f"{size} bytes (0x{size:X})"


def _rom_report(rom: Rom, path: str | None) -> dict:
    info = detect_system(bytes(rom.data))
    return {"path": path, "system": info.to_dict(), **rom.digests()}


def cmd_apply(args: argparse.Namespace) -> int:
    rom_path = args.rom or args.rom_pos
    patch_path = args.patch or args.patch_pos
    if not rom_path or not patch_path:
        raise LegacyPatchError("apply needs a ROM and a patch file")

    rom_bytes = _read(rom_path)
    patch_bytes = _read(patch_path)
    fmt = detect(patch_bytes, patch_path)
    if args.format and args.format.lower() not in (fmt.name.lower(), "auto"):
        fmt = _format_by_name(args.format)

    output = args.out or _default_output(rom_path, ".patched")
    report: dict = {
        "tool": "legacypatch",
        "version": __version__,
        "command": "apply",
        "rom": _rom_report(Rom.from_bytes(rom_bytes, rom_path), rom_path),
        "patch": {"path": patch_path, **fmt.inspect(patch_bytes).to_dict()},
        "output": output,
        "dry_run": bool(args.dry_run),
    }

    messages: list[str] = []
    options: dict = {}
    if fmt.name == "BSP":
        options = {"menus": list(args.menu or []), "printer": messages.append}

    try:
        patched, summary = fmt.apply(
            rom_bytes, patch_bytes, ignore_checksum=args.ignore_checksum, **options
        )
    except LegacyPatchError as exc:
        if not args.json:
            raise
        report["ok"] = False
        report["error"] = str(exc)
        _print_json(report)
        return 1

    report["ok"] = True
    report["patch"] = {"path": patch_path, **summary.to_dict()}
    if messages:
        report["messages"] = messages
    report["result"] = Rom.from_bytes(patched).digests()
    if not args.dry_run:
        _write(output, patched)
    if args.json:
        _print_json(report)
        return 0

    print(f"format   {summary.format}" + (f" {summary.version}" if summary.version else ""))
    print(f"records  {summary.records}")
    print(f"rom      {_human_size(len(rom_bytes))}  {rom_path}")
    print(f"result   {_human_size(len(patched))}")
    for note in summary.notes:
        print(f"note     {note}")
    for text in messages:
        print(f"message  {text}")
    if args.dry_run:
        print("dry run  nothing written")
    else:
        print(f"wrote    {output}")
    return 0


def _format_by_name(name: str):
    from .formats import BY_NAME

    fmt = BY_NAME.get(name.lower())
    if fmt is None:
        raise LegacyPatchError(
            f"unknown format {name!r}; run `legacypatch formats` for the list"
        )
    return fmt


def _collect_codes(args: argparse.Namespace) -> list[str]:
    codes: list[str] = []
    for code in args.code or []:
        codes.append(code)
    if args.codes:
        for chunk in args.codes.replace(",", " ").split():
            codes.append(chunk)
    for path in args.codes_file or []:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise LegacyPatchError(f"cannot read {path}: {exc.strerror}") from exc
        for line in text.splitlines():
            line = line.split("#", 1)[0].split(";", 1)[0].strip()
            for token in line.replace(",", " ").split():
                codes.append(token)
    return [code for code in codes if code]


def cmd_game_genie(args: argparse.Namespace) -> int:
    rom_path = args.rom or args.rom_pos
    if not rom_path:
        raise LegacyPatchError("game-genie needs a ROM")
    raw_codes = _collect_codes(args)
    if not raw_codes:
        raise LegacyPatchError("no codes given; use --code, --codes or --codes-file")

    rom_bytes = _read(rom_path)
    rom = Rom.from_bytes(rom_bytes, rom_path)
    info = detect_system(rom_bytes)
    system = args.system or (info.name if info.name in SYSTEMS else None)

    decoded = []
    failures: list[dict] = []
    for code in raw_codes:
        try:
            decoded.append(decode(code, system))
        except CodeFormatError as exc:
            failures.append({"code": code, "error": str(exc)})

    output = args.out or _default_output(rom_path, ".genie")
    report: dict = {
        "tool": "legacypatch",
        "version": __version__,
        "command": "game-genie",
        "rom": _rom_report(rom, rom_path),
        "system": system,
        "output": output,
        "dry_run": bool(args.dry_run),
        "codes": [cheat.to_dict() for cheat in decoded],
        "invalid": failures,
    }
    if not decoded:
        report["ok"] = False
        if args.json:
            _print_json(report)
            return 1
        for failure in failures:
            print(f"error    {failure['code']}: {failure['error']}", file=sys.stderr)
        return 1

    patched, results, notes = apply_codes(rom, decoded, mapping=args.mapping)
    report["ok"] = all(result.status != "rejected" for result in results)
    report["results"] = [result.to_dict() for result in results]
    if notes:
        report["notes"] = notes
    report["result"] = Rom.from_bytes(patched).digests()
    if report["ok"] and not args.dry_run:
        _write(output, patched)

    if args.json:
        _print_json(report)
        return 0 if report["ok"] else 1

    for result in results:
        offset = f"0x{result.offset:06X}" if result.offset is not None else "-"
        line = f"{result.status:<8} {result.cheat.code:<10} {result.cheat.system:<8} {offset}"
        if result.message:
            line += f"  {result.message}"
        print(line)
    for failure in failures:
        print(f"invalid  {failure['code']:<10} {failure['error']}")
    for note in notes:
        print(f"note     {note}")
    if not report["ok"]:
        print("error    at least one code was rejected; nothing written", file=sys.stderr)
        return 1
    if args.dry_run:
        print("dry run  nothing written")
    else:
        print(f"wrote    {output}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    if not args.rom and not args.patch and not args.json:
        raise LegacyPatchError("info needs --rom and/or --patch")
    report: dict = {"tool": "legacypatch", "version": __version__, "command": "info"}
    if args.rom:
        rom = Rom.from_file(args.rom)
        report["rom"] = _rom_report(rom, args.rom)
    if args.patch:
        patch_bytes = _read(args.patch)
        fmt = detect(patch_bytes, args.patch)
        report["patch"] = {"path": args.patch, **fmt.inspect(patch_bytes).to_dict()}
    report["formats"] = {"supported": supported_table(), "unsupported": unsupported_table()}

    if args.json:
        _print_json(report)
        return 0

    if "rom" in report:
        rom = report["rom"]
        print(f"rom      {rom['path']}")
        print(f"system   {rom['system']['name']}")
        if rom["system"].get("mapping"):
            print(f"mapping  {rom['system']['mapping']}")
        if rom["system"].get("header_size"):
            print(f"header   {rom['system']['header_size']} bytes")
        print(f"size     {_human_size(rom['size'])}")
        for name in ("crc32", "md5", "sha1", "sha256"):
            print(f"{name:<8} {rom[name]}")
    if "patch" in report:
        patch = report["patch"]
        print(f"patch    {patch['path']}")
        print(f"format   {patch['format']}" + (f" {patch['version']}" if patch.get("version") else ""))
        print(f"records  {patch['records']}")
        if patch.get("target_size") is not None:
            print(f"target   {_human_size(patch['target_size'])}")
        if patch.get("min_offset") is not None:
            print(
                f"range    0x{patch['min_offset']:X}-0x{patch['max_offset']:X}"
            )
        for note in patch.get("notes", []):
            print(f"note     {note}")
    return 0


def cmd_formats(args: argparse.Namespace) -> int:
    supported = supported_table()
    unsupported = unsupported_table()
    if args.json:
        _print_json({"tool": "legacypatch", "version": __version__, "supported": supported, "unsupported": unsupported})
        return 0
    print("supported")
    for row in supported:
        extensions = ", ".join(row["extensions"])
        versions = ", ".join(row["versions"])
        print(f"  {row['name']:<7} {extensions:<10} {versions}")
    print("recognised but not implemented")
    for row in unsupported:
        first, _, rest = row["reason"].partition(". ")
        print(f"  {row['extension']:<9} {first}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="legacypatch",
        description="Apply legacy ROM patches and Game Genie codes (pure Python).",
    )
    parser.add_argument("--version", action="version", version=f"legacypatch {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    apply_parser = subparsers.add_parser("apply", help="apply a patch file to a ROM")
    apply_parser.add_argument("rom_pos", nargs="?", metavar="ROM", help="ROM image")
    apply_parser.add_argument("patch_pos", nargs="?", metavar="PATCH", help="patch file")
    apply_parser.add_argument("--rom", help="ROM image (overrides the positional)")
    apply_parser.add_argument("--patch", help="patch file (overrides the positional)")
    apply_parser.add_argument("-o", "--out", help="output image (default: <rom>.patched<ext>)")
    apply_parser.add_argument("--format", help="force a format instead of using the magic bytes")
    apply_parser.add_argument(
        "--ignore-checksum",
        action="store_true",
        help="apply even when the patch says the ROM is a different dump",
    )
    apply_parser.add_argument(
        "--menu",
        action="append",
        type=int,
        metavar="N",
        help="answer for each BSP menu, in order (BSP patches only)",
    )
    apply_parser.add_argument("--dry-run", action="store_true", help="validate and report, write nothing")
    apply_parser.add_argument("--json", action="store_true", help="machine-readable report")
    apply_parser.set_defaults(func=cmd_apply)

    genie_parser = subparsers.add_parser("game-genie", help="write Game Genie codes into a ROM")
    genie_parser.add_argument("rom_pos", nargs="?", metavar="ROM", help="ROM image")
    genie_parser.add_argument("--rom", help="ROM image (overrides the positional)")
    genie_parser.add_argument("-c", "--code", action="append", help="one code (repeatable)")
    genie_parser.add_argument("--codes", help="codes separated by spaces, commas or newlines")
    genie_parser.add_argument("--codes-file", action="append", help="file with one code per line")
    genie_parser.add_argument("--system", choices=SYSTEMS, help="console the codes belong to")
    genie_parser.add_argument(
        "--mapping", choices=("lorom", "hirom", "exhirom"), help="override SNES address mapping"
    )
    genie_parser.add_argument("-o", "--out", help="output image (default: <rom>.genie<ext>)")
    genie_parser.add_argument("--dry-run", action="store_true", help="decode and report, write nothing")
    genie_parser.add_argument("--json", action="store_true", help="machine-readable report")
    genie_parser.set_defaults(func=cmd_game_genie)

    info_parser = subparsers.add_parser("info", help="describe a ROM and/or a patch")
    info_parser.add_argument("--rom", help="ROM image")
    info_parser.add_argument("--patch", help="patch file")
    info_parser.add_argument("--json", action="store_true", help="machine-readable report")
    info_parser.set_defaults(func=cmd_info)

    formats_parser = subparsers.add_parser("formats", help="list supported and unsupported formats")
    formats_parser.add_argument("--json", action="store_true", help="machine-readable report")
    formats_parser.set_defaults(func=cmd_formats)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except LegacyPatchError as exc:
        if getattr(args, "json", False):
            _print_json(
                {
                    "tool": "legacypatch",
                    "version": __version__,
                    "command": args.command,
                    "ok": False,
                    "error": str(exc),
                }
            )
            return 1
        print(f"legacypatch: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
