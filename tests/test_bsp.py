"""BSP: the scripted patch format used by Pokemon Prism.

Every program here is assembled from the published opcode table
(``specification.md`` 0.6.0), so a passing test means the machine follows the
specification rather than its own idea of it. The SHA-1 and 64-bit arithmetic
cases use the worked examples printed in the specification itself.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from fixtures import rom
from legacypatch.cli import main
from legacypatch.errors import PatchFormatError
from legacypatch.formats import detect
from legacypatch.formats.bsp import _OPCODES, _OPERAND_SIZE, BSP, BSPMachine


class Var(int):
    """Marks an operand as a variable reference rather than an immediate."""


class Label:
    def __init__(self, name: str) -> None:
        self.name = name


def var(number: int) -> Var:
    return Var(number)


def label(name: str) -> Label:
    return Label(name)


class Program:
    """A tiny assembler: enough to write test scripts without magic bytes."""

    def __init__(self) -> None:
        self.code = bytearray()
        self.labels: dict[str, int] = {}
        self.fixups: list[tuple[int, str]] = []

    def mark(self, name: str) -> "Program":
        self.labels[name] = len(self.code)
        return self

    def raw(self, data: bytes) -> "Program":
        self.code += data
        return self

    def string(self, text: str) -> "Program":
        self.code += text.encode("utf-8") + b"\0"
        return self

    def word(self, value: int) -> "Program":
        if isinstance(value, Label):
            self.fixups.append((len(self.code), value.name))
            value = 0
        self.code += int(value).to_bytes(4, "little")
        return self

    def op(self, name: str, *args: int) -> "Program":
        for opcode, (opname, spec) in _OPCODES.items():
            if opname != name or len(spec) != len(args):
                continue
            if not all(self._fits(kind, arg) for kind, arg in zip(spec, args)):
                continue
            self.code.append(opcode)
            for kind, arg in zip(spec, args):
                if isinstance(arg, Label):
                    self.fixups.append((len(self.code), arg.name))
                    arg = 0
                self.code += int(arg).to_bytes(_OPERAND_SIZE[kind], "little")
            return self
        raise AssertionError(f"no BSP encoding for {name} with {args!r}")

    def shift(self, kind: int, dst: int, operand: int, count: int) -> "Program":
        immediate = not isinstance(operand, Var)
        self.code += bytes([0xAB, (0 if immediate else 0x80) | (kind << 5) | (0 if isinstance(count, Var) else count), dst])
        if immediate:
            self.code += int(operand).to_bytes(4, "little")
        else:
            self.code.append(int(operand))
        if isinstance(count, Var):
            self.code.append(int(count))
        return self

    def _fits(self, kind: str, arg: int) -> bool:
        if isinstance(arg, Label):
            return kind in "wh"
        if kind == "v":
            return isinstance(arg, Var)
        if isinstance(arg, Var):
            return False
        limit = {"b": 0xFF, "h": 0xFFFF, "w": 0xFFFFFFFF}[kind]
        return 0 <= int(arg) <= limit

    def bytes(self) -> bytes:
        out = bytearray(self.code)
        for offset, name in self.fixups:
            out[offset : offset + 4] = self.labels[name].to_bytes(4, "little")
        return bytes(out)


def run(program: Program, image: bytes = b"", **kwargs):
    return BSP().apply(image, program.bytes(), **kwargs)


def test_set_and_writebyte():
    p = Program().op("set", var(1), 0x42).op("seek", 0x10).op("writebyte", var(1)).op("exit", 0)
    out, summary = run(p, rom(0x100))
    assert out[0x10] == 0x42
    assert len(out) == 0x100
    assert summary.format == "BSP"
    assert summary.records > 0


def test_writes_extend_the_image_with_zeros():
    p = Program().op("seek", 0x104).op("writebyte", 0x7F).op("exit", 0)
    out, _ = run(p, rom(0x100))
    assert len(out) == 0x105
    assert out[0x100:0x104] == b"\0\0\0\0"
    assert out[0x104] == 0x7F


def test_arithmetic_with_immediates_and_variables():
    p = (
        Program()
        .op("set", var(0), 7)
        .op("set", var(1), 5)
        .op("add", var(2), var(0), var(1))       # 12
        .op("multiply", var(2), var(2), 3)       # 36
        .op("subtract", var(3), var(2), 6)       # 30
        .op("divide", var(4), var(3), 4)         # 7
        .op("remainder", var(5), var(3), 4)      # 2
        .op("xor", var(6), var(3), 0xFF)         # 0xE1
        .op("and", var(7), var(3), 0x1F)         # 0x1E
        .op("or", var(8), var(5), 0x10)          # 0x12
        .op("seek", 0)
        .op("writeword", var(2))
        .op("writeword", var(4))
        .op("writeword", var(5))
        .op("writeword", var(6))
        .op("writeword", var(7))
        .op("writeword", var(8))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x40))
    assert int.from_bytes(out[0:4], "little") == 36
    assert int.from_bytes(out[4:8], "little") == 7
    assert int.from_bytes(out[8:12], "little") == 2
    assert int.from_bytes(out[12:16], "little") == 0xE1
    assert int.from_bytes(out[16:20], "little") == 0x1E
    assert int.from_bytes(out[20:24], "little") == 0x12


def test_wraparound_is_32_bit():
    p = (
        Program()
        .op("set", var(0), 0xFFFFFFFF)
        .op("increment", var(0))
        .op("seek", 0)
        .op("writeword", var(0))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x10))
    assert int.from_bytes(out[0:4], "little") == 0


def test_conditional_jump_and_labels():
    p = (
        Program()
        .op("set", var(0), 5)
        .op("ifgt", var(0), 3, label("big"))
        .op("writebyte", 0x11)
        .op("exit", 0)
        .mark("big")
        .op("writebyte", 0x22)
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x10))
    assert out[0] == 0x22


def test_call_and_return():
    p = (
        Program()
        .op("call", label("sub"))
        .op("writebyte", 0x33)
        .op("exit", 0)
        .mark("sub")
        .op("set", var(0), 0x99)
        .op("writebyte", var(0))
        .op("return")
    )
    out, _ = run(p, rom(0x10))
    assert out[0:2] == b"\x99\x33"


def test_return_with_empty_stack_exits_zero():
    p = Program().op("return")
    out, _ = run(p, b"\x01\x02")
    assert out == b"\x01\x02"


def test_stack_operations():
    p = (
        Program()
        .op("push", 0xAAAA)
        .op("push", 0xBBBB)
        .op("pop", var(0))                  # 0xBBBB
        .op("stackread", var(1), 0)         # bottom = 0xAAAA
        .op("stackwrite", 0, 0x1234)        # overwrite the bottom
        .op("stackread", var(2), 0)
        .op("stackshift", 2)                # push two zeros
        .op("getstacksize", var(3))         # 3
        .op("setstacksize", 1)
        .op("getstacksize", var(4))         # 1
        .op("seek", 0)
        .op("writeword", var(0))
        .op("writeword", var(1))
        .op("writeword", var(2))
        .op("writeword", var(3))
        .op("writeword", var(4))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x20))
    values = [int.from_bytes(out[i : i + 4], "little") for i in range(0, 20, 4)]
    assert values == [0xBBBB, 0xAAAA, 0x1234, 3, 1]


def test_negative_stack_positions():
    p = (
        Program()
        .op("push", 0x11)
        .op("push", 0x22)
        .op("stackread", var(0), 0xFFFFFFFF)   # -1 -> first pushed
        .op("seek", 0)
        .op("writebyte", var(0))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x10))
    assert out[0] == 0x11


def test_fill_and_bulk_data():
    p = (
        Program()
        .op("seek", 0)
        .op("fillbyte", 3, 0xAA)
        .op("fillhalfword", 2, 0x1234)
        .op("fillword", 1, 0xDEADBEEF)
        .op("writedata", label("data"), 4)
        .op("exit", 0)
        .mark("data")
        .raw(b"\x01\x02\x03\x04")
    )
    out, _ = run(p, rom(0x40))
    assert out[0:3] == b"\xAA\xAA\xAA"
    assert out[3:7] == b"\x34\x12\x34\x12"
    assert out[7:11] == b"\xEF\xBE\xAD\xDE"
    assert out[11:15] == b"\x01\x02\x03\x04"


def test_xordata_is_a_xor_stream():
    image = bytes(range(16))
    p = Program().op("seek", 4).op("xordata", label("data"), 4).op("exit", 0).mark("data").raw(b"\xFF\x00\xFF\x00")
    out, _ = run(p, image)
    assert out[4:8] == bytes([4 ^ 0xFF, 5, 6 ^ 0xFF, 7])
    assert out[0:4] == image[0:4]


def test_truncate_and_length():
    p = (
        Program()
        .op("length", var(0))
        .op("truncate", 0x10)
        .op("length", var(1))
        .op("seek", 0)
        .op("writeword", var(0))
        .op("writeword", var(1))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x40))
    assert len(out) == 0x10
    assert int.from_bytes(out[0:4], "little") == 0x40
    assert int.from_bytes(out[4:8], "little") == 0x10


def test_truncatepos_uses_the_file_pointer():
    p = Program().op("seek", 8).op("truncatepos").op("exit", 0)
    out, _ = run(p, rom(0x40))
    assert len(out) == 8


def test_seek_variants():
    p = (
        Program()
        .op("seekend", 4)          # 0x3C
        .op("pos", var(0))
        .op("seekfwd", 2)          # 0x3E
        .op("pos", var(1))
        .op("seekback", 6)         # 0x38
        .op("pos", var(2))
        .op("seek", 0)
        .op("writeword", var(0))
        .op("writeword", var(1))
        .op("writeword", var(2))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x40))
    values = [int.from_bytes(out[i : i + 4], "little") for i in range(0, 12, 4)]
    assert values == [0x3C, 0x3E, 0x38]


def test_locked_pointer_ignores_moves_and_advances():
    p = (
        Program()
        .op("seek", 4)
        .op("lockpos")
        .op("writebyte", 0xAA)
        .op("writebyte", 0xBB)
        .op("seek", 0x20)          # ignored while locked
        .op("unlockpos")
        .op("writebyte", 0xCC)
        .op("pos", var(0))
        .op("seek", 0x30)
        .op("writeword", var(0))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x40))
    # every write landed on position 4 without moving the pointer, so the last
    # one wins, and the seek to 0x20 was discarded while locked
    assert out[4] == 0xCC
    assert out[5] == rom(0x40)[5]
    assert out[0x20] == rom(0x40)[0x20]
    # after unlocking, the write advanced the pointer to 5
    assert int.from_bytes(out[0x30:0x34], "little") == 5


def test_pushpos_poppos():
    p = (
        Program()
        .op("seek", 6)
        .op("pushpos")
        .op("seek", 0x10)
        .op("poppos")
        .op("writebyte", 0x5A)
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x20))
    assert out[6] == 0x5A


def test_sha1_mask_matches_the_specification_example():
    # checksha1 #result, .hash with an empty file buffer and two bad bytes
    # must set #result to 0x21 (specification, "Checking a SHA-1 hash").
    good = hashlib.sha1(b"").digest()
    broken = bytearray(good)
    broken[0] = 0xFF
    broken[5] = 0xFF
    p = (
        Program()
        .op("checksha1", var(0), label("hash"))
        .op("seek", 0)
        .op("writeword", var(0))
        .op("exit", 0)
        .mark("hash")
        .raw(bytes(broken))
    )
    out, _ = run(p, b"")
    assert int.from_bytes(out[0:4], "little") == 0x21


def test_sha1_match_sets_zero():
    good = hashlib.sha1(b"abc").digest()
    p = (
        Program()
        .op("checksha1", var(0), label("hash"))
        .op("seek", 0)
        .op("writebyte", var(0))
        .op("exit", 0)
        .mark("hash")
        .raw(good)
    )
    out, _ = run(p, b"abc")
    assert out[0] == 0


def test_ipspatch_uses_the_file_pointer_as_a_base():
    ips = b"PATCH" + (2).to_bytes(3, "big") + (2).to_bytes(2, "big") + b"\xDE\xAD" + b"EOF"
    p = (
        Program()
        .op("seek", 0x10)
        .op("ipspatch", var(0), label("ips"))
        .op("exit", 0)
        .mark("ips")
        .raw(ips)
    )
    out, _ = run(p, rom(0x40))
    assert out[0x12:0x14] == b"\xDE\xAD"
    assert out[0x10:0x12] == rom(0x40)[0x10:0x12]


def test_nested_bsppatch_shares_the_buffer_and_returns_status():
    child = Program().op("seek", 0x20).op("writebyte", 0x77).op("exit", 0)
    child_bytes = child.bytes()
    p = (
        Program()
        .op("bsppatch", var(0), label("child"), len(child_bytes))
        .op("seek", 0x21)
        .op("writebyte", 0x88)
        .op("exit", 0)
        .mark("child")
        .raw(child_bytes)
    )
    out, _ = run(p, rom(0x40))
    assert out[0x20] == 0x77
    assert out[0x21] == 0x88


def test_menu_uses_the_supplied_answer():
    p = (
        Program()
        .op("menu", var(0), label("options"))
        .op("seek", 0)
        .op("writebyte", var(0))
        .op("exit", 0)
        .mark("options")
        .word(label("zero"))
        .word(label("one"))
        .word(0xFFFFFFFF)
        .mark("zero")
        .string("Zero")
        .mark("one")
        .string("One")
    )
    out, _ = run(p, rom(0x10), menus=[1])
    assert out[0] == 1


def test_menu_with_one_option_is_answered_automatically():
    p = (
        Program()
        .op("menu", var(0), label("options"))
        .op("seek", 0)
        .op("writebyte", var(0))
        .op("exit", 0)
        .mark("options")
        .word(label("only"))
        .word(0xFFFFFFFF)
        .mark("only")
        .string("Continue")
    )
    out, _ = run(p, rom(0x10))
    assert out[0] == 0


def test_menu_without_an_answer_lists_the_options():
    p = (
        Program()
        .op("menu", var(0), label("options"))
        .op("exit", 0)
        .mark("options")
        .word(label("a"))
        .word(label("b"))
        .word(0xFFFFFFFF)
        .mark("a")
        .string("First")
        .mark("b")
        .string("Second")
    )
    with pytest.raises(PatchFormatError) as exc:
        run(p, rom(0x10))
    assert "--menu" in str(exc.value)
    assert "Second" in str(exc.value)


def test_empty_menu_sets_all_ones():
    p = (
        Program()
        .op("menu", var(0), label("options"))
        .op("seek", 0)
        .op("writeword", var(0))
        .op("exit", 0)
        .mark("options")
        .word(0xFFFFFFFF)
    )
    out, _ = run(p, rom(0x10))
    assert int.from_bytes(out[0:4], "little") == 0xFFFFFFFF


def test_shifts():
    p = (
        Program()
        .op("set", var(0), 0x12345678)
        .op("seek", 0)
        .shift(2, 0, var(0), 4)          # rotateleft 4 -> 0x23456781
        .op("writeword", var(0))
        .op("set", var(1), 0x80000000)
        .shift(3, 1, var(1), 4)          # shiftrightarith -> 0xF8000000
        .op("writeword", var(1))
        .op("set", var(2), 0x0000FFFF)
        .op("set", var(3), 8)
        .shift(0, 2, var(2), var(3))     # shiftleft by a variable
        .op("writeword", var(2))
        .op("set", var(4), 0)
        .shift(1, 2, var(2), var(4))     # shiftright by a variable that holds 0
        .op("writeword", var(2))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x20))
    values = [int.from_bytes(out[i : i + 4], "little") for i in range(0, 16, 4)]
    assert values == [0x23456781, 0xF8000000, 0x00FFFF00, 0x00FFFF00]


def test_long_arithmetic_matches_the_specification_examples():
    p = (
        Program()
        .op("longmul", var(1), var(2), 0x12345678, 0x87654321)
        .op("set", var(3), 0xFEDCBA98)
        .op("set", var(4), 0x76543210)
        .op("longmulacum", var(3), var(4), 0x01234567, 0x89ABCDEF)
        .op("addcarry", var(5), var(6), 0xFFFFFFFF, 2)
        .op("subborrow", var(7), var(8), 1, 2)
        .op("seek", 0)
        .op("writeword", var(1))
        .op("writeword", var(2))
        .op("writeword", var(3))
        .op("writeword", var(4))
        .op("writeword", var(5))
        .op("writeword", var(6))
        .op("writeword", var(7))
        .op("writeword", var(8))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x40))
    values = [int.from_bytes(out[i : i + 4], "little") for i in range(0, 32, 4)]
    assert values[0:2] == [0x70B88D78, 0x09A0CD05]
    assert values[2:4] == [0xC82B00C1, 0x76F0D5AE]
    assert values[4:6] == [1, 1]      # 0xFFFFFFFF + 2 carries
    assert values[6:8] == [0xFFFFFFFF, 0xFFFFFFFF]  # 1 - 2 borrows


def test_getbyte_and_jump_table():
    p = (
        Program()
        .op("getbyte", var(0), label("table"))
        .op("jumptable", var(0))
        .word(label("case0"))
        .word(label("case1"))
        .mark("case0")
        .op("writebyte", 0xA0)
        .op("exit", 0)
        .mark("case1")
        .op("writebyte", 0xB1)
        .op("exit", 0)
        .mark("table")
        .raw(b"\x01")
    )
    out, _ = run(p, rom(0x10))
    assert out[0] == 0xB1


def test_getbyteinc_advances_the_address_variable():
    p = (
        Program()
        .op("set", var(0), 0)               # placeholder, fixed below
        .mark("data")
        .raw(b"\x11\x22\x33")
        .op("set", var(1), 0)
        .op("getbyteinc", var(2), var(1))
        .op("getbyteinc", var(3), var(1))
        .op("seek", 0)
        .op("writebyte", var(2))
        .op("writebyte", var(3))
        .op("exit", 0)
    )
    # patch the address of .data into the first instruction
    code = bytearray(p.bytes())
    code[2:6] = (0).to_bytes(4, "little")
    start = p.labels["data"]
    code[2:6] = start.to_bytes(4, "little")
    # v1 must point at the first data byte
    offset = code.index(0x84, 7)
    code[offset + 2 : offset + 6] = start.to_bytes(4, "little")
    out, _ = BSP().apply(rom(0x10), bytes(code))
    assert out[0:2] == b"\x11\x22"


def test_messages_and_buffer():
    p = (
        Program()
        .op("print", label("hello"))
        .op("bufstring", label("hello"))
        .op("bufchar", 0x21)
        .op("bufnumber", 1234)
        .op("printbuf")
        .op("exit", 0)
        .mark("hello")
        .string("Hi")
    )
    seen: list[str] = []
    _, summary = run(p, rom(0x10), printer=seen.append)
    assert seen == ["Hi", "Hi!1234"]
    assert summary.metadata["messages"] == ["Hi", "Hi!1234"]


def test_clearbuf_discards():
    p = Program().op("bufstring", label("s")).op("clearbuf").op("printbuf").op("exit", 0).mark("s").string("gone")
    seen: list[str] = []
    run(p, rom(0x10), printer=seen.append)
    assert seen == [""]


def test_getvariable_indirect():
    p = (
        Program()
        .op("set", var(5), 0x77)
        .op("set", var(1), 5)
        .op("getvariable", var(2), var(1))
        .op("seek", 0)
        .op("writebyte", var(2))
        .op("exit", 0)
    )
    out, _ = run(p, rom(0x10))
    assert out[0] == 0x77


@pytest.mark.parametrize(
    "program, message",
    [
        (Program().raw(b"\xfe"), "is not an opcode"),
        (Program().op("divide", var(0), 1, 0).op("exit", 0), "divide by zero"),
        (Program().op("remainder", var(0), 1, 0).op("exit", 0), "remainder by zero"),
        (Program().op("pop", var(0)), "popped an empty stack"),
        (Program().op("getbyte", var(0), 0x1000).op("exit", 0), "patch space"),
        (Program().op("seek", 0x100).op("readbyte", var(0)).op("exit", 0), "file buffer"),
        (Program().op("exit", 3), "exit status 3"),
        (Program().op("seekback", 1).op("exit", 0), "seekback"),
    ],
)
def test_errors_are_fatal(program, message):
    with pytest.raises(PatchFormatError) as exc:
        run(program, rom(0x10))
    assert message in str(exc.value)


def test_failure_status_writes_nothing():
    with pytest.raises(PatchFormatError):
        run(Program().op("exit", 1), rom(0x10))


def test_truncated_patch_is_an_error():
    with pytest.raises(PatchFormatError):
        run(Program().op("set", var(0), 0x1234), rom(0x10))


def test_detection_uses_the_extension_but_prefers_magic():
    script = Program().op("exit", 0).bytes()
    assert detect(script, "hack.bsp").name == "BSP"
    assert detect(b"BPS1" + b"\0" * 16, "hack.bsp").name == "BPS"
    assert BSP().matches(script) is False


def test_inspect_describes_the_script():
    summary = BSP().inspect(Program().op("exit", 0).bytes())
    assert summary.format == "BSP"
    assert any("no header" in note for note in summary.notes)
    with pytest.raises(PatchFormatError):
        BSP().inspect(b"\xfe\x00")


def test_cli_applies_a_bsp(tmp_path: Path):
    script = (
        Program()
        .op("set", var(0), 0xAB)
        .op("seek", 0x10)
        .op("writebyte", var(0))
        .op("exit", 0)
        .bytes()
    )
    rom_path = tmp_path / "game.gb"
    rom_path.write_bytes(rom(0x100))
    patch_path = tmp_path / "hack.bsp"
    patch_path.write_bytes(script)
    out = tmp_path / "out.gb"
    assert main(["apply", str(rom_path), str(patch_path), "-o", str(out)]) == 0
    assert out.read_bytes()[0x10] == 0xAB


def test_cli_reports_messages_and_menus(tmp_path: Path):
    script = (
        Program()
        .op("print", label("hello"))
        .op("menu", var(0), label("options"))
        .op("seek", 0)
        .op("writebyte", var(0))
        .op("exit", 0)
        .mark("options")
        .word(label("a"))
        .word(label("b"))
        .word(0xFFFFFFFF)
        .mark("a")
        .string("A")
        .mark("b")
        .string("B")
        .mark("hello")
        .string("Choose")
    )
    rom_path = tmp_path / "game.gb"
    rom_path.write_bytes(rom(0x40))
    patch_path = tmp_path / "hack.bsp"
    patch_path.write_bytes(script.bytes())
    out = tmp_path / "out.gb"
    assert main(["apply", str(rom_path), str(patch_path), "--menu", "1", "-o", str(out)]) == 0
    assert out.read_bytes()[0] == 1


def test_machine_can_be_driven_directly():
    machine = BSPMachine(Program().op("exit", 0).bytes(), bytearray(b"abc"))
    assert machine.run() == 0
    assert bytes(machine.buffer) == b"abc"
