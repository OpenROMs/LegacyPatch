"""The command line, driven the way the OpenROM plugin drives it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fixtures import build_ips, ines_rom, rom
from legacypatch.cli import main


def write(tmp_path: Path, name: str, data: bytes) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_apply_positional(tmp_path):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "fix.ips", build_ips([(0x10, b"\xAB")]))
    out = tmp_path / "out.sfc"
    assert main(["apply", rom_path, patch_path, "-o", str(out)]) == 0
    assert out.read_bytes()[0x10] == 0xAB


def test_apply_flags_and_default_output(tmp_path):
    rom_path = write(tmp_path, "game.gb", rom(0x80))
    write(tmp_path, "fix.ips", build_ips([(0x20, b"\xCD")]))
    assert main(["apply", "--rom", rom_path, "--patch", str(tmp_path / "fix.ips")]) == 0
    default = tmp_path / "game.patched.gb"
    assert default.exists()
    assert default.read_bytes()[0x20] == 0xCD


def test_apply_json_report(tmp_path, capsys):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "fix.ips", build_ips([(0x10, b"\xAB")]))
    out = tmp_path / "out.sfc"
    assert main(["apply", "--rom", rom_path, "--patch", patch_path, "--out", str(out), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["patch"]["format"] == "IPS"
    assert report["patch"]["records"] == 1
    assert report["rom"]["system"]["name"] == "unknown"
    assert report["result"]["size"] == 0x100


def test_apply_dry_run_writes_nothing(tmp_path):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "fix.ips", build_ips([(0x10, b"\xAB")]))
    out = tmp_path / "out.sfc"
    assert main(["apply", rom_path, patch_path, "-o", str(out), "--dry-run"]) == 0
    assert not out.exists()


def test_apply_reports_a_missing_file(tmp_path, capsys):
    assert main(["apply", "--rom", str(tmp_path / "nope.sfc"), "--patch", "x.ips"]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_apply_unsupported_format_explains_itself(tmp_path, capsys):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "hack.spatch", b"SPATCH\x00" + b"\x00" * 200)
    assert main(["apply", rom_path, patch_path]) == 1
    message = capsys.readouterr().err
    assert "SPATCH" in message
    assert "IPS" in message


def test_apply_unsupported_format_json(tmp_path, capsys):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "hack.nmp", b"\x00" * 64)
    assert main(["apply", "--rom", rom_path, "--patch", patch_path, "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert ".nmp" in report["error"]


def test_game_genie_multiple_codes(tmp_path, capsys):
    rom_path = write(tmp_path, "game.nes", ines_rom(0x8000))
    out = tmp_path / "out.nes"
    assert (
        main(
            [
                "game-genie",
                "--rom",
                rom_path,
                "--codes",
                "SXIOPO, GOSSIP",
                "--out",
                str(out),
                "--json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["system"] == "nes"
    assert [row["status"] for row in report["results"]] == ["applied", "applied"]
    assert out.read_bytes()[0x11E9] == 0xAD


def test_game_genie_needs_the_system_for_letters(tmp_path, capsys):
    rom_path = write(tmp_path, "game.bin", rom(0x100))
    assert main(["game-genie", "--rom", rom_path, "--code", "SXIOPO"]) == 1
    assert "ambiguous" in capsys.readouterr().err


def test_game_genie_codes_file(tmp_path):
    rom_path = write(tmp_path, "game.nes", ines_rom(0x8000))
    codes = tmp_path / "codes.txt"
    codes.write_text("# lives\nSXIOPO\n; time\nGOSSIP\n", encoding="utf-8")
    out = tmp_path / "out.nes"
    assert main(["game-genie", rom_path, "--codes-file", str(codes), "-o", str(out)]) == 0
    assert out.read_bytes()[0x11E9] == 0xAD


def test_info_json(tmp_path, capsys):
    rom_path = write(tmp_path, "game.sfc", rom(0x100))
    patch_path = write(tmp_path, "fix.ips", build_ips([(0x10, b"\xAB")]))
    assert main(["info", "--rom", rom_path, "--patch", patch_path, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rom"]["crc32"]
    assert report["patch"]["format"] == "IPS"
    names = {row["name"] for row in report["formats"]["supported"]}
    assert {"IPS", "IPS32", "BPS", "UPS", "APS", "PPF", "DPS", "EBP"} <= names


def test_info_requires_something(capsys):
    assert main(["info"]) == 1
    assert "needs --rom" in capsys.readouterr().err


def test_info_json_without_inputs_lists_the_formats(capsys):
    assert main(["info", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    names = {row["name"] for row in report["formats"]["supported"]}
    assert "BSP" in names
    assert "rom" not in report and "patch" not in report


def test_formats_json(capsys):
    assert main(["formats", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    extensions = {row["extension"] for row in report["unsupported"]}
    assert {".spatch", ".fst", ".xpc", ".nmp"} <= extensions
    names = {row["name"] for row in report["supported"]}
    assert "BSP" in names


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert "legacypatch 1.1.0" in capsys.readouterr().out
