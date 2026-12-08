"""A small full-screen text editor for the TUI's text views.

    Enter        confirm
    Shift+Enter  cancel   (Esc also cancels, for terminals that cannot
                           tell Shift+Enter apart from Enter)

Windows: keys are read with ReadConsoleInputW, which reports the Shift state
of Enter in both the classic console and Windows Terminal.
macOS/Linux: the kitty keyboard protocol and xterm modifyOtherKeys are
switched on so terminals that support them report Shift+Enter distinctly.
"""
from __future__ import annotations

import os
import shutil
import sys

CANCEL = object()


def _render(title: str, text: str, cursor: int, hint: str) -> None:
    cols = max(20, shutil.get_terminal_size((80, 24)).columns - 4)
    out = ["\x1b[H\x1b[2J", f"\x1b[1m{title}\x1b[0m\r\n\r\n"]
    lines = [text[i:i + cols] for i in range(0, len(text), cols)] or [""]
    if len(text) % cols == 0 and text:
        lines.append("")
    for line in lines:
        out.append("  " + line + "\r\n")
    out.append("\r\n\x1b[2m" + hint + "\x1b[0m")
    row = 3 + cursor // cols
    col = 3 + cursor % cols
    out.append(f"\x1b[{row};{col}H")
    sys.stdout.write("".join(out))
    sys.stdout.flush()


HINT = "(Enter to confirm, Shift+Enter to cancel)"


def read_text(title: str, initial: str = "", hint: str = HINT):
    """Return the edited text, or CANCEL. Ctrl+C raises KeyboardInterrupt."""
    if not sys.stdin.isatty():
        print(title)
        try:
            value = input("> ")
        except EOFError:
            return CANCEL
        return value if value else initial
    if os.name == "nt":
        return _read_windows(title, initial, hint)
    return _read_posix(title, initial, hint)


# ----------------------------------------------------------------- editing
class _Buffer:
    def __init__(self, text: str) -> None:
        self.text = text.replace("\r", " ").replace("\n", " ")
        self.cur = len(self.text)

    def insert(self, s: str) -> None:
        s = s.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("\t", " ")
        s = "".join(ch for ch in s if ch >= " ")
        self.text = self.text[:self.cur] + s + self.text[self.cur:]
        self.cur += len(s)

    def backspace(self) -> None:
        if self.cur:
            self.text = self.text[:self.cur - 1] + self.text[self.cur:]
            self.cur -= 1

    def delete(self) -> None:
        self.text = self.text[:self.cur] + self.text[self.cur + 1:]

    def move(self, d: int) -> None:
        self.cur = max(0, min(len(self.text), self.cur + d))

    def clear(self) -> None:
        self.text, self.cur = "", 0


# ----------------------------------------------------------------- Windows
def _read_windows(title: str, initial: str, hint: str):
    import ctypes
    from ctypes import wintypes as wt

    k32 = ctypes.windll.kernel32

    class KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [("bKeyDown", wt.BOOL), ("wRepeatCount", wt.WORD), ("wVirtualKeyCode", wt.WORD),
                    ("wVirtualScanCode", wt.WORD), ("uChar", wt.WCHAR), ("dwControlKeyState", wt.DWORD)]

    class _EVENT(ctypes.Union):
        _fields_ = [("KeyEvent", KEY_EVENT_RECORD), ("_pad", ctypes.c_byte * 16)]

    class INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", wt.WORD), ("Event", _EVENT)]

    STD_INPUT, STD_OUTPUT = -10, -11
    k32.GetStdHandle.restype = wt.HANDLE
    k32.ReadConsoleInputW.argtypes = [wt.HANDLE, ctypes.POINTER(INPUT_RECORD), wt.DWORD, ctypes.POINTER(wt.DWORD)]
    hin, hout = k32.GetStdHandle(STD_INPUT), k32.GetStdHandle(STD_OUTPUT)
    in_mode, out_mode = wt.DWORD(), wt.DWORD()
    k32.GetConsoleMode(hin, ctypes.byref(in_mode))
    k32.GetConsoleMode(hout, ctypes.byref(out_mode))
    ENABLE_WINDOW_INPUT, ENABLE_EXTENDED_FLAGS = 0x0008, 0x0080
    k32.SetConsoleMode(hin, ENABLE_WINDOW_INPUT | ENABLE_EXTENDED_FLAGS)   # raw keys, no echo, Ctrl+C as key
    k32.SetConsoleMode(hout, out_mode.value | 0x0004)                     # VT sequences
    SHIFT, KEY_EVENT = 0x0010, 0x0001
    VK = dict(RETURN=0x0D, ESC=0x1B, BACK=0x08, DELETE=0x2E, LEFT=0x25, RIGHT=0x27, HOME=0x24, END=0x23)

    buf = _Buffer(initial)
    rec, count, pending = INPUT_RECORD(), wt.DWORD(), wt.DWORD()
    try:
        _render(title, buf.text, buf.cur, hint)
        while True:
            k32.ReadConsoleInputW(hin, ctypes.byref(rec), 1, ctypes.byref(count))
            if rec.EventType != KEY_EVENT:
                if rec.EventType == 0x0004:        # window resized
                    _render(title, buf.text, buf.cur, hint)
                continue
            ev = rec.Event.KeyEvent
            if not ev.bKeyDown:
                continue
            vk, ch = ev.wVirtualKeyCode, ev.uChar
            for _ in range(max(1, ev.wRepeatCount)):
                if vk == VK["RETURN"]:
                    k32.GetNumberOfConsoleInputEvents(hin, ctypes.byref(pending))
                    if pending.value > 2:              # part of a multi-line paste
                        buf.insert(" ")
                    elif ev.dwControlKeyState & SHIFT:
                        return CANCEL
                    else:
                        return buf.text.strip()
                elif vk == VK["ESC"]:
                    return CANCEL
                elif ch == "\x03":
                    raise KeyboardInterrupt
                elif vk == VK["BACK"]:
                    buf.backspace()
                elif vk == VK["DELETE"]:
                    buf.delete()
                elif vk == VK["LEFT"]:
                    buf.move(-1)
                elif vk == VK["RIGHT"]:
                    buf.move(1)
                elif vk == VK["HOME"]:
                    buf.cur = 0
                elif vk == VK["END"]:
                    buf.cur = len(buf.text)
                elif ch == "\x15":                     # Ctrl+U clears the line
                    buf.clear()
                elif ch and ch >= " ":
                    buf.insert(ch)
            _render(title, buf.text, buf.cur, hint)
    finally:
        k32.SetConsoleMode(hin, in_mode.value)
        k32.SetConsoleMode(hout, out_mode.value)
        sys.stdout.write("\x1b[H\x1b[2J")
        sys.stdout.flush()


# ----------------------------------------------------------------- POSIX
def _read_posix(title: str, initial: str, hint: str):
    import codecs
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    buf = _Buffer(initial)

    def more(timeout: float = 0.03) -> bool:
        return bool(select.select([fd], [], [], timeout)[0])

    def read_char() -> str:
        while True:
            s = decoder.decode(os.read(fd, 1))
            if s:
                return s

    def read_csi() -> str:
        seq = ""
        while True:
            c = read_char()
            seq += c
            if "\x40" <= c <= "\x7e" and not (c == "[" and seq == "["):
                return seq

    # kitty protocol (disambiguate) + xterm modifyOtherKeys + bracketed paste
    sys.stdout.write("\x1b[>1u\x1b[>4;1m\x1b[?2004h")
    try:
        tty.setraw(fd)
        _render(title, buf.text, buf.cur, hint)
        while True:
            c = read_char()
            if c in ("\r", "\n"):
                return buf.text.strip()
            if c == "\x03":
                raise KeyboardInterrupt
            if c in ("\x7f", "\x08"):
                buf.backspace()
            elif c == "\x15":
                buf.clear()
            elif c == "\x01":
                buf.cur = 0
            elif c == "\x05":
                buf.cur = len(buf.text)
            elif c == "\x1b":
                if not more():
                    return CANCEL                                  # bare Esc
                nxt = read_char()
                if nxt in ("\r", "\n"):
                    return CANCEL                                  # Alt/Shift+Enter in some terminals
                if nxt not in "[O":
                    continue
                seq = read_csi() if nxt == "[" else read_char()
                if seq in ("13;2u", "27;2;13~", "13;2~"):
                    return CANCEL                                  # Shift+Enter
                if seq in ("27u",):
                    return CANCEL                                  # Esc (kitty)
                if seq in ("13u",):
                    return buf.text.strip()
                if seq == "200~":                                  # bracketed paste
                    pasted = ""
                    while not pasted.endswith("\x1b[201~"):
                        pasted += read_char()
                    buf.insert(pasted[:-6])
                elif seq in ("D",):
                    buf.move(-1)
                elif seq in ("C",):
                    buf.move(1)
                elif seq in ("H", "1~", "7~"):
                    buf.cur = 0
                elif seq in ("F", "4~", "8~"):
                    buf.cur = len(buf.text)
                elif seq == "3~":
                    buf.delete()
                elif seq.endswith("u") and seq[:-1].isdigit():         # kitty-encoded plain key
                    ch = chr(int(seq[:-1]))
                    if ch >= " ":
                        buf.insert(ch)
                elif seq.endswith(";5u") and seq[:-3].isdigit():       # kitty-encoded Ctrl+key
                    ch = chr(int(seq[:-3])).lower()
                    if ch == "c":
                        raise KeyboardInterrupt
                    if ch == "u":
                        buf.clear()
                    elif ch == "a":
                        buf.cur = 0
                    elif ch == "e":
                        buf.cur = len(buf.text)
            elif c >= " ":
                buf.insert(c)
            _render(title, buf.text, buf.cur, hint)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sys.stdout.write("\x1b[<u\x1b[>4;0m\x1b[?2004l\x1b[H\x1b[2J")
        sys.stdout.flush()


def pause(message: str = "Press Enter to continue") -> None:
    try:
        input(f"\n{message}")
    except EOFError:
        pass
