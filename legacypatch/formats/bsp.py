"""BSP — Binary Script Patching, the scripted format behind Pokémon Prism.

A BSP is not a diff: it is a small program that edits the ROM. The format was
written for Pokémon Prism by aaaaaa123456789 and released into the public domain
along with a compiler, a reference patcher and a 1,152-line specification
(``github.com/aaaaaa123456789/bsp``, specification 0.6.0). Polished Crystal and
other Prism-era hacks use it too.

There is no header and no magic number: the whole file *is* patch space, and
execution starts at address 0. That is why :meth:`BSP.matches` always returns
False — the format can only be identified by its extension or an explicit
``--format bsp``. A BPS patch renamed to ``.bsp`` is still caught by its
``BPS1`` magic, because detection tries magic numbers before extensions.

The machine
-----------
* 256 word variables, a word instruction pointer, an unbounded stack of words,
  a message buffer, and a file buffer initialised with the source ROM.
* A current file pointer with a *locked* state; while locked it cannot be
  moved, and reads/writes leave it alone.
* Writes past the end of the file buffer extend it, zero-filling the gap.
  Reads past the end of either space are fatal, as is every other error.
* ``exit 0`` means success and the file buffer becomes the output; any other
  status means failure and nothing is written.

Two instructions need a host decision: ``print`` (a message for the user) and
``menu`` (a choice). This implementation collects messages and answers menus
from a list of indices supplied by the caller; a menu with a single option is
answered automatically, since there is nothing to choose. A multi-option menu
with no answer supplied is an error that lists the options rather than a silent
guess.
"""

from __future__ import annotations

import hashlib
from typing import Callable

from ..errors import PatchFormatError
from .base import Format, PatchSummary

#: The specification caps every space at 32 bits.
MAX_IMAGE_SIZE = 0xFFFFFFFF
#: Nesting limit for ``bsppatch``; real patches nest once at most.
MAX_DEPTH = 32
#: Runaway guard, far above anything a real patch needs.
MAX_STEPS = 100_000_000

_OPERAND_SIZE = {"v": 1, "b": 1, "h": 2, "w": 4}

_OPCODES: dict[int, tuple[str, str]] = {}


def _ops(first: int, specs: list[str], name: str) -> None:
    for index, spec in enumerate(specs):
        _OPCODES[first + index] = (name, spec)


_ops(0x00, [""], "nop")
_ops(0x01, [""], "return")
_ops(0x02, ["w", "v"], "jump")
_ops(0x04, ["w", "v"], "call")
_ops(0x06, ["w", "v"], "exit")
_ops(0x08, ["w", "v"], "push")
_ops(0x0A, ["v"], "pop")
_ops(0x0B, ["v"], "length")
_ops(0x0C, ["v"], "readbyte")
_ops(0x0D, ["v"], "readhalfword")
_ops(0x0E, ["v"], "readword")
_ops(0x0F, ["v"], "pos")
_ops(0x10, ["vw", "vv"], "getbyte")
_ops(0x12, ["vw", "vv"], "gethalfword")
_ops(0x14, ["vw", "vv"], "getword")
_ops(0x16, ["vw", "vv"], "checksha1")
_ops(0x18, ["b", "v"], "writebyte")
_ops(0x1A, ["h", "v"], "writehalfword")
_ops(0x1C, ["w", "v"], "writeword")
_ops(0x1E, ["w", "v"], "truncate")
_ops(0x20, ["vww", "vwv", "vvw", "vvv"], "add")
_ops(0x24, ["vww", "vwv", "vvw", "vvv"], "subtract")
_ops(0x28, ["vww", "vwv", "vvw", "vvv"], "multiply")
_ops(0x2C, ["vww", "vwv", "vvw", "vvv"], "divide")
_ops(0x30, ["vww", "vwv", "vvw", "vvv"], "remainder")
_ops(0x34, ["vww", "vwv", "vvw", "vvv"], "and")
_ops(0x38, ["vww", "vwv", "vvw", "vvv"], "or")
_ops(0x3C, ["vww", "vwv", "vvw", "vvv"], "xor")
_ops(0x40, ["vww", "vwv", "vvw", "vvv"], "iflt")
_ops(0x44, ["vww", "vwv", "vvw", "vvv"], "ifle")
_ops(0x48, ["vww", "vwv", "vvw", "vvv"], "ifgt")
_ops(0x4C, ["vww", "vwv", "vvw", "vvv"], "ifge")
_ops(0x50, ["vww", "vwv", "vvw", "vvv"], "ifeq")
_ops(0x54, ["vww", "vwv", "vvw", "vvv"], "ifne")
_ops(0x58, ["vw", "vv"], "jumpz")
_ops(0x5A, ["vw", "vv"], "jumpnz")
_ops(0x5C, ["vw", "vv"], "callz")
_ops(0x5E, ["vw", "vv"], "callnz")
_ops(0x60, ["w", "v"], "seek")
_ops(0x62, ["w", "v"], "seekfwd")
_ops(0x64, ["w", "v"], "seekback")
_ops(0x66, ["w", "v"], "seekend")
_ops(0x68, ["w", "v"], "print")
_ops(0x6A, ["vw", "vv"], "menu")
_ops(0x6C, ["ww", "wv", "vw", "vv"], "xordata")
_ops(0x70, ["wb", "wv", "vb", "vv"], "fillbyte")
_ops(0x74, ["wh", "wv", "vh", "vv"], "fillhalfword")
_ops(0x78, ["ww", "wv", "vw", "vv"], "fillword")
_ops(0x7C, ["ww", "wv", "vw", "vv"], "writedata")
_ops(0x80, [""], "lockpos")
_ops(0x81, [""], "unlockpos")
_ops(0x82, [""], "truncatepos")
_ops(0x83, ["v"], "jumptable")
_ops(0x84, ["vw", "vv"], "set")
_ops(0x86, ["vw", "vv"], "ipspatch")
_ops(0x88, ["ww", "wv", "vw", "vv"], "stackwrite")
_ops(0x8C, ["vw", "vv"], "stackread")
_ops(0x8E, ["w", "v"], "stackshift")
_ops(0x90, ["v"], "retz")
_ops(0x91, ["v"], "retnz")
_ops(0x92, [""], "pushpos")
_ops(0x93, [""], "poppos")
_ops(0x94, ["vww", "vwv", "vvw", "vvv"], "bsppatch")
_ops(0x98, ["vv"], "getbyteinc")
_ops(0x99, ["vv"], "gethalfwordinc")
_ops(0x9A, ["vv"], "getwordinc")
_ops(0x9B, ["v"], "increment")
_ops(0x9C, ["vv"], "getbytedec")
_ops(0x9D, ["vv"], "gethalfworddec")
_ops(0x9E, ["vv"], "getworddec")
_ops(0x9F, ["v"], "decrement")
_ops(0xA0, ["w", "v"], "bufstring")
_ops(0xA2, ["w", "v"], "bufchar")
_ops(0xA4, ["w", "v"], "bufnumber")
_ops(0xA6, [""], "printbuf")
_ops(0xA7, [""], "clearbuf")
_ops(0xA8, ["w", "v"], "setstacksize")
_ops(0xAA, ["v"], "getstacksize")
_ops(0xAC, ["v"], "getfilebyte")
_ops(0xAD, ["v"], "getfilehalfword")
_ops(0xAE, ["v"], "getfileword")
_ops(0xAF, ["vv"], "getvariable")
_ops(0xB0, ["vvww", "vvwv", "vvvw", "vvvv"], "addcarry")
_ops(0xB4, ["vvww", "vvwv", "vvvw", "vvvv"], "subborrow")
_ops(0xB8, ["vvww", "vvwv", "vvvw", "vvvv"], "longmul")
_ops(0xBC, ["vvww", "vvwv", "vvvw", "vvvv"], "longmulacum")

_SHIFTS = ("shiftleft", "shiftright", "rotateleft", "shiftrightarith")
_U32 = 0xFFFFFFFF


class _Exit(Exception):
    """Raised by ``exit`` to unwind to :meth:`BSPMachine.run`."""

    def __init__(self, status: int) -> None:
        self.status = status & _U32


class _Cursor:
    """The current file pointer, shared with nested ``bsppatch`` scripts."""

    __slots__ = ("pos", "locked")

    def __init__(self, pos: int = 0, locked: bool = False) -> None:
        self.pos = pos
        self.locked = locked


class BSPMachine:
    """One BSP script: its own variables, stack and patch space."""

    def __init__(
        self,
        patch: bytes,
        buffer: bytearray,
        cursor: _Cursor | None = None,
        *,
        printer: Callable[[str], None] | None = None,
        menus: list[int] | None = None,
        depth: int = 0,
    ) -> None:
        self.patch = patch
        self.buffer = buffer
        self.cursor = cursor if cursor is not None else _Cursor()
        self.vars = [0] * 256
        self.stack: list[int] = []
        self.ip = 0
        self.msgbuf = ""
        self.printer = printer
        self.menus = menus if menus is not None else []
        self.depth = depth
        self.steps = 0
        self.messages: list[str] = []

    # -- space access -----------------------------------------------------
    def _patch_bytes(self, addr: int, count: int) -> bytes:
        if addr < 0 or count < 0 or addr + count > len(self.patch):
            raise PatchFormatError(
                f"BSP read past the end of patch space at 0x{addr:x} "
                f"({count} bytes, patch is {len(self.patch)} bytes)"
            )
        return self.patch[addr : addr + count]

    def _patch_int(self, addr: int, size: int) -> int:
        return int.from_bytes(self._patch_bytes(addr, size), "little")

    def _ensure(self, end: int) -> None:
        if end > MAX_IMAGE_SIZE:
            raise PatchFormatError("BSP tried to grow the image past 4 GiB")
        if end > len(self.buffer):
            self.buffer.extend(b"\0" * (end - len(self.buffer)))

    def _write(self, pos: int, data: bytes) -> None:
        if not data:
            return
        if pos < 0:
            raise PatchFormatError("BSP wrote before the start of the file buffer")
        self._ensure(pos + len(data))
        self.buffer[pos : pos + len(data)] = data

    def _read(self, pos: int, count: int) -> bytes:
        if pos < 0 or pos + count > len(self.buffer):
            raise PatchFormatError(
                f"BSP read past the end of the file buffer at 0x{pos:x} "
                f"(buffer is {len(self.buffer)} bytes)"
            )
        return bytes(self.buffer[pos : pos + count])

    def _advance(self, amount: int) -> None:
        if not self.cursor.locked:
            self.cursor.pos = (self.cursor.pos + amount) & _U32

    def _string(self, addr: int) -> str:
        end = self.patch.find(b"\0", addr)
        if end < 0:
            raise PatchFormatError(f"BSP string at 0x{addr:x} is not terminated")
        raw = self.patch[addr:end]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PatchFormatError(f"BSP string at 0x{addr:x} is not valid UTF-8") from exc
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
            raise PatchFormatError(f"BSP string at 0x{addr:x} contains a surrogate")
        return text

    def _emit(self, text: str) -> None:
        self.messages.append(text)
        if self.printer is not None:
            self.printer(text)

    # -- execution --------------------------------------------------------
    def run(self) -> int:
        try:
            self._loop()
        except _Exit as exc:
            return exc.status
        raise PatchFormatError("BSP ran off the end without an exit instruction")

    def _loop(self) -> None:
        while True:
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise PatchFormatError("BSP exceeded the instruction limit")
            opcode = self._patch_int(self.ip, 1)
            if opcode == 0xAB:
                self._shift()
                continue
            entry = _OPCODES.get(opcode)
            if entry is None:
                raise PatchFormatError(
                    f"undefined BSP opcode 0x{opcode:02x} at 0x{self.ip:x}"
                )
            name, spec = entry
            raw = []
            cur = self.ip + 1
            for kind in spec:
                size = _OPERAND_SIZE[kind]
                raw.append(self._patch_int(cur, size))
                cur += size
            self.ip = cur
            self._execute(name, spec, raw)

    def _execute(self, name: str, spec: str, raw: list[int]) -> None:
        def val(index: int) -> int:
            return self.vars[raw[index]] if spec[index] == "v" else raw[index]

        dst = raw[0] if raw else 0

        if name == "nop":
            return
        if name == "set":
            self.vars[dst] = val(1)
        elif name == "getvariable":
            self.vars[dst] = self.vars[self.vars[raw[1]] & 0xFF]
        elif name == "increment":
            self.vars[dst] = (self.vars[dst] + 1) & _U32
        elif name == "decrement":
            self.vars[dst] = (self.vars[dst] - 1) & _U32
        elif name in ("add", "subtract", "multiply", "divide", "remainder", "and", "or", "xor"):
            self.vars[dst] = self._arith(name, val(1), val(2))
        elif name in ("addcarry", "subborrow", "longmul", "longmulacum"):
            self._long(name, dst, raw[1], val(2), val(3))
        elif name == "push":
            self.stack.append(val(0))
        elif name == "pop":
            if not self.stack:
                raise PatchFormatError("BSP popped an empty stack")
            self.vars[dst] = self.stack.pop()
        elif name == "jump":
            self.ip = val(0)
        elif name in ("jumpz", "jumpnz", "callz", "callnz"):
            if bool(self.vars[dst]) != name.endswith("nz"):
                return
            if name.startswith("call"):
                self.stack.append(self.ip)
            self.ip = val(1)
        elif name == "call":
            self.stack.append(self.ip)
            self.ip = val(0)
        elif name in ("return", "retz", "retnz"):
            if name != "return" and bool(self.vars[dst]) != name.endswith("nz"):
                return
            if not self.stack:
                raise _Exit(0)
            self.ip = self.stack.pop()
        elif name in ("iflt", "ifle", "ifgt", "ifge", "ifeq", "ifne"):
            left, right = val(0), val(1)
            test = {
                "iflt": left < right,
                "ifle": left <= right,
                "ifgt": left > right,
                "ifge": left >= right,
                "ifeq": left == right,
                "ifne": left != right,
            }[name]
            if test:
                self.ip = val(2)
        elif name == "exit":
            raise _Exit(val(0))
        elif name == "length":
            self.vars[dst] = min(len(self.buffer), _U32)
        elif name == "truncate":
            self._truncate(val(0))
        elif name == "truncatepos":
            self._truncate(self.cursor.pos)
        elif name == "pos":
            self.vars[dst] = self.cursor.pos
        elif name == "lockpos":
            self.cursor.locked = True
        elif name == "unlockpos":
            self.cursor.locked = False
        elif name == "pushpos":
            self.stack.append(self.cursor.pos)
        elif name == "poppos":
            if not self.stack:
                raise PatchFormatError("BSP popped an empty stack")
            target = self.stack.pop()
            if not self.cursor.locked:
                self.cursor.pos = target
        elif name in ("seek", "seekfwd", "seekback", "seekend"):
            self._seek(name, val(0))
        elif name in ("readbyte", "readhalfword", "readword"):
            size = {"readbyte": 1, "readhalfword": 2, "readword": 4}[name]
            self.vars[dst] = int.from_bytes(self._read(self.cursor.pos, size), "little")
            self._advance(size)
        elif name in ("getfilebyte", "getfilehalfword", "getfileword"):
            size = {"getfilebyte": 1, "getfilehalfword": 2, "getfileword": 4}[name]
            self.vars[dst] = int.from_bytes(self._read(self.cursor.pos, size), "little")
        elif name in ("writebyte", "writehalfword", "writeword"):
            size = {"writebyte": 1, "writehalfword": 2, "writeword": 4}[name]
            mask = (1 << (8 * size)) - 1
            self._write(self.cursor.pos, (val(0) & mask).to_bytes(size, "little"))
            self._advance(size)
        elif name in ("fillbyte", "fillhalfword", "fillword"):
            size = {"fillbyte": 1, "fillhalfword": 2, "fillword": 4}[name]
            mask = (1 << (8 * size)) - 1
            count = val(0)
            chunk = (val(1) & mask).to_bytes(size, "little") * count
            self._write(self.cursor.pos, chunk)
            self._advance(len(chunk))
        elif name in ("writedata", "xordata"):
            data = self._patch_bytes(val(0), val(1))
            if not data:
                return
            start = self.cursor.pos
            if name == "xordata":
                self._ensure(start + len(data))
                data = bytes(
                    a ^ b for a, b in zip(self.buffer[start : start + len(data)], data)
                )
            self._write(start, data)
            self._advance(len(data))
        elif name in ("getbyte", "gethalfword", "getword"):
            size = {"getbyte": 1, "gethalfword": 2, "getword": 4}[name]
            self.vars[dst] = self._patch_int(val(1), size)
        elif name in ("getbyteinc", "gethalfwordinc", "getwordinc",
                      "getbytedec", "gethalfworddec", "getworddec"):
            size = 2 if "halfword" in name else 4 if "word" in name else 1
            addr_var = raw[1]
            self.vars[dst] = self._patch_int(self.vars[addr_var], size)
            if dst != addr_var:
                delta = -size if "dec" in name else size
                self.vars[addr_var] = (self.vars[addr_var] + delta) & _U32
        elif name == "checksha1":
            digest = hashlib.sha1(bytes(self.buffer)).digest()
            expected = self._patch_bytes(val(1), 20)
            mask = 0
            for index, (a, b) in enumerate(zip(digest, expected)):
                if a != b:
                    mask |= 1 << index
            self.vars[dst] = mask
        elif name == "print":
            self._emit(self._string(val(0)))
        elif name in ("bufstring", "bufchar", "bufnumber"):
            self._append(name, val(0))
        elif name == "printbuf":
            self._emit(self.msgbuf)
            self.msgbuf = ""
        elif name == "clearbuf":
            self.msgbuf = ""
        elif name == "menu":
            self.vars[dst] = self._menu(val(1))
        elif name == "jumptable":
            target = self.ip + 4 * self.vars[dst]
            if target > _U32:
                raise PatchFormatError("BSP jumptable address overflowed")
            self.ip = self._patch_int(target, 4)
        elif name == "stackread":
            self.vars[dst] = self.stack[self._stack_index(val(1))]
        elif name == "stackwrite":
            self.stack[self._stack_index(val(0))] = val(1)
        elif name == "stackshift":
            amount = val(0)
            if amount & 0x80000000:
                amount -= 1 << 32
            if amount > 0:
                self.stack.extend([0] * amount)
            elif amount < 0:
                if -amount > len(self.stack):
                    raise PatchFormatError("BSP stack shift popped too many values")
                del self.stack[amount:]
        elif name == "getstacksize":
            self.vars[dst] = min(len(self.stack), _U32)
        elif name == "setstacksize":
            self._stack_resize(val(0))
        elif name == "ipspatch":
            self.vars[dst] = self._ips(val(1))
        elif name == "bsppatch":
            self.vars[dst] = self._nested(val(1), val(2))
        else:  # pragma: no cover - the table and the dispatcher must agree
            raise PatchFormatError(f"BSP instruction {name!r} is not implemented")

    # -- instruction helpers ---------------------------------------------
    def _arith(self, name: str, left: int, right: int) -> int:
        if name == "add":
            return (left + right) & _U32
        if name == "subtract":
            return (left - right) & _U32
        if name == "multiply":
            return (left * right) & _U32
        if name in ("divide", "remainder"):
            if right == 0:
                raise PatchFormatError(f"BSP {name} by zero")
            return left // right if name == "divide" else left % right
        if name == "and":
            return left & right
        if name == "or":
            return left | right
        return left ^ right

    def _long(self, name: str, dst: int, second: int, left: int, right: int) -> None:
        if name == "addcarry":
            total = left + right
            carry = total > _U32
            if dst != second:
                self.vars[dst] = total & _U32
            if carry:
                self.vars[second] = (self.vars[second] + 1) & _U32
        elif name == "subborrow":
            borrow = left < right
            if dst != second:
                self.vars[dst] = (left - right) & _U32
            if borrow:
                self.vars[second] = (self.vars[second] - 1) & _U32
        else:
            product = left * right
            low = product & _U32
            high = (product >> 32) & _U32
            if name == "longmul":
                self.vars[dst] = high if dst == second else low
                self.vars[second] = high
            else:
                total = ((self.vars[second] << 32) | self.vars[dst]) + product
                low = total & _U32
                high = (total >> 32) & _U32
                self.vars[dst] = low
                self.vars[second] = high

    def _shift(self) -> None:
        second = self._patch_int(self.ip + 1, 1)
        immediate = not second & 0x80
        kind = _SHIFTS[(second >> 5) & 3]
        count = second & 0x1F
        cur = self.ip + 2
        dst = self._patch_int(cur, 1)
        cur += 1
        if immediate:
            operand = self._patch_int(cur, 4)
            cur += 4
        else:
            operand = self.vars[self._patch_int(cur, 1)]
            cur += 1
        if count == 0:
            count = self.vars[self._patch_int(cur, 1)] & 0x1F
            cur += 1
        self.ip = cur

        value = operand & _U32
        if kind == "shiftleft":
            result = (value << count) & _U32
        elif kind == "shiftright":
            result = value >> count
        elif kind == "rotateleft":
            result = value if count == 0 else ((value << count) | (value >> (32 - count))) & _U32
        else:
            result = value >> count
            if value & 0x80000000 and count:
                result |= (_U32 << (32 - count)) & _U32
        self.vars[dst] = result & _U32

    def _seek(self, name: str, value: int) -> None:
        if self.cursor.locked:
            return
        pos = self.cursor.pos
        if name == "seek":
            self.cursor.pos = value
        elif name == "seekfwd":
            if pos + value > _U32:
                raise PatchFormatError("BSP seekfwd overflowed the file pointer")
            self.cursor.pos = pos + value
        elif name == "seekback":
            if value > pos:
                raise PatchFormatError("BSP seekback underflowed the file pointer")
            self.cursor.pos = pos - value
        else:
            if value > len(self.buffer):
                raise PatchFormatError("BSP seekend underflowed the file pointer")
            self.cursor.pos = len(self.buffer) - value

    def _truncate(self, size: int) -> None:
        if size > MAX_IMAGE_SIZE:
            raise PatchFormatError("BSP tried to truncate the image past 4 GiB")
        if size < len(self.buffer):
            del self.buffer[size:]
        else:
            self.buffer.extend(b"\0" * (size - len(self.buffer)))

    def _stack_index(self, position: int) -> int:
        if position & 0x80000000:
            position -= 1 << 32
        index = len(self.stack) - 1 - position if position >= 0 else -position - 1
        if not 0 <= index < len(self.stack):
            raise PatchFormatError(f"BSP stack position {position} does not exist")
        return index

    def _stack_resize(self, size: int) -> None:
        if size > len(self.stack):
            self.stack.extend([0] * (size - len(self.stack)))
        elif size < len(self.stack):
            del self.stack[size:]

    def _append(self, name: str, value: int) -> None:
        if name == "bufstring":
            self.msgbuf += self._string(value)
        elif name == "bufnumber":
            self.msgbuf += str(value)
        else:
            if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                raise PatchFormatError(f"BSP bufchar 0x{value:x} is not a character")
            self.msgbuf += chr(value)

    def _menu(self, addr: int) -> int:
        pointers: list[int] = []
        cur = addr
        while True:
            pointer = self._patch_int(cur, 4)
            cur += 4
            if pointer == _U32:
                break
            pointers.append(pointer)
        if not pointers:
            return _U32
        labels = [self._string(pointer) for pointer in pointers]
        if self.menus:
            choice = self.menus.pop(0)
            if not 0 <= choice < len(labels):
                raise PatchFormatError(
                    f"BSP menu answer {choice} is out of range (0-{len(labels) - 1})"
                )
        elif len(labels) == 1:
            choice = 0
        else:
            listing = "\n".join(f"  {i}: {text}" for i, text in enumerate(labels))
            raise PatchFormatError(
                "this BSP asks a question and there is no answer to give; "
                f"re-run with --menu N for each menu, in order:\n{listing}"
            )
        self._emit(labels[choice])
        return choice

    def _ips(self, addr: int) -> int:
        if self._patch_bytes(addr, 5) != b"PATCH":
            raise PatchFormatError(f"BSP ipspatch at 0x{addr:x} has no PATCH header")
        cur = addr + 5
        base = self.cursor.pos
        while True:
            offset = int.from_bytes(self._patch_bytes(cur, 3), "big")
            cur += 3
            if offset == 0x454F46:
                return cur
            size = int.from_bytes(self._patch_bytes(cur, 2), "big")
            cur += 2
            if size:
                data = self._patch_bytes(cur, size)
                cur += size
            else:
                count = int.from_bytes(self._patch_bytes(cur, 2), "big")
                cur += 2
                data = self._patch_bytes(cur, 1) * count
                cur += 1
            self._write(base + offset, data)

    def _nested(self, addr: int, length: int) -> int:
        if self.depth + 1 > MAX_DEPTH:
            raise PatchFormatError("BSP bsppatch nested too deeply")
        child = BSPMachine(
            self._patch_bytes(addr, length),
            self.buffer,
            self.cursor,
            printer=self.printer,
            menus=self.menus,
            depth=self.depth + 1,
        )
        status = child.run()
        self.messages.extend(child.messages)
        self.steps += child.steps
        return status


class BSP(Format):
    name = "BSP"
    extensions = (".bsp",)
    versions = ("0.6.0",)

    def matches(self, patch: bytes) -> bool:
        """BSP has no magic number, so it never matches by content."""
        return False

    def inspect(self, patch: bytes) -> PatchSummary:
        if not patch:
            raise PatchFormatError("the BSP patch is empty")
        if patch[0] not in _OPCODES and patch[0] != 0xAB:
            raise PatchFormatError(
                f"not a BSP script: the first byte 0x{patch[0]:02x} is not an opcode"
            )
        return PatchSummary(
            format="BSP",
            metadata={"bytes": len(patch)},
            notes=[
                "BSP is a script, not a diff: it has no header and no checksums, "
                "and its output depends on which menu options are chosen"
            ],
        )

    def apply(
        self,
        rom: bytes,
        patch: bytes,
        *,
        ignore_checksum: bool = False,
        menus: list[int] | None = None,
        printer: Callable[[str], None] | None = None,
    ) -> tuple[bytes, PatchSummary]:
        summary = self.inspect(patch)
        machine = BSPMachine(patch, bytearray(rom), printer=printer, menus=menus)
        status = machine.run()
        if status != 0:
            raise PatchFormatError(
                f"the BSP reported failure (exit status {status}); "
                "the ROM was not written"
            )
        summary.records = machine.steps
        summary.notes.append(f"{machine.steps} instructions executed")
        summary.target_size = len(machine.buffer)
        summary.metadata["messages"] = machine.messages
        return bytes(machine.buffer), summary
