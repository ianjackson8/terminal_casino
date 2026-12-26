'''
The casino's public chat room (2.2). Everyone in the casino, in the lobby or at any table, shares one room;
the House keeps it (casino/house.py: post_chat). Claude players' table talk is heard there too.

` (backtick) opens the chat panel on the right and starts typing. Enter sends, Esc stops typing but keeps
the panel up, and ` with nothing typed hides it again. While it's hidden, a new message pops up for a few
seconds at the top right.

In the lobby the casino draws the panel itself (Chat.panel). At a table the game owns the screen, so an
Overlay paints the panel over the right edge of whatever the game draws, and keeps a copy of the game's
screen (casino/vt.py) to put back what was underneath when the panel closes. Keys pass through
Chat.filter_keys first, so a game never sees what's typed into the chat.

Author: Ian Jackson
'''

from __future__ import annotations

import io
import os
import shutil
import threading
import time
from typing import Callable, List, Optional

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from casino.vt import Screen

KEY = "`"
TOAST_S = 6.0
NAME_STYLE = {"me": "bold gold1", "ai": "bold magenta", "friend": "bold cyan", "host": "bold green"}


class Chat:
    def __init__(self, me: str, messages: Callable[[], List[dict]], send: Callable[[str], Optional[str]]):
        self.me = me
        self.messages = messages             # the room, newest last (HouseLink.chat)
        self.send = send                     # post a message: None, or why it didn't go
        self.visible = False
        self.typing = False
        self.buffer = ""
        self.unread = 0
        self.error: Optional[str] = None
        self.toast: Optional[dict] = None
        self.toast_at = 0.0
        self.on_change: Callable[[], None] = lambda: None
        self._esc = b""                      # an escape sequence being swallowed while typing

    # -- the room --
    def heard(self, msg: dict) -> None:
        '''A message arrived from the House.'''
        if (msg.get("who") or "").lower() != self.me.lower() and not self.visible:
            self.unread += 1
            self.toast, self.toast_at = msg, time.monotonic()
        self.on_change()

    def notify(self, msg: dict) -> None:
        '''A pop-up that isn't a chat message (money arriving, say): shown, not counted as unread.'''
        if not self.visible:
            self.toast, self.toast_at = msg, time.monotonic()
        self.on_change()

    def toast_live(self) -> Optional[dict]:
        if self.toast is not None and not self.visible and time.monotonic() - self.toast_at < TOAST_S:
            return self.toast
        return None

    # -- keys (decoded: the lobby's key reader) --
    def key(self, key: str) -> bool:
        '''Handle a key if it's the chat's. True when it was used (the caller ignores it).'''
        if not self.typing:
            if key != KEY:
                return False
            self.visible, self.typing, self.unread, self.toast, self.error = True, True, 0, None, None
            self.on_change()
            return True
        if key == "enter":
            text = self.buffer.strip()
            self.buffer = ""
            if text:
                self.error = self.send(text)
            self.typing = False
        elif key == "esc":
            self.typing = False
        elif key == "backspace":
            self.buffer = self.buffer[:-1]
        elif key == KEY and not self.buffer:
            self.visible = self.typing = False
        elif len(key) == 1 and key.isprintable():
            if len(self.buffer) < 200:
                self.buffer += key
        self.on_change()
        return True

    # -- keys (raw bytes: a game's input stream) --
    def filter_keys(self, data: bytes) -> bytes:
        '''Take the chat's keys out of what's going to a game; return the rest.'''
        out = bytearray()
        i = 0
        while i < len(data):
            b = data[i:i + 1]
            if self._esc:                                # swallowing an arrow key or similar while typing
                self._esc += b
                i += 1
                if len(self._esc) > 2 and (b.isalpha() or b == b"~"):
                    self._esc = b""
                continue
            if not self.typing:
                if b == KEY.encode():
                    self.key(KEY)
                else:
                    out += b
                i += 1
                continue
            if b == b"\x1b":
                if i + 1 < len(data) and data[i + 1:i + 2] in (b"[", b"O"):
                    self._esc = b"\x1b"
                else:
                    self.key("esc")
                i += 1
            elif b in (b"\r", b"\n"):
                self.key("enter")
                i += 1
            elif b in (b"\x7f", b"\x08"):
                self.key("backspace")
                i += 1
            elif b == b"\x03":                           # Ctrl-C still reaches the game (leave the table)
                out += b
                i += 1
            elif data[i] < 0x20:
                i += 1
            else:
                lead = data[i]
                n = 2 if lead >> 5 == 0b110 else 3 if lead >> 4 == 0b1110 else 4 if lead >> 3 == 0b11110 else 1
                self.key(data[i:i + n].decode("utf-8", "ignore") or "")
                i += n
        return bytes(out)

    # -- drawing --
    def _lines(self, width: int, rows: int) -> List[Text]:
        '''The newest messages that fit in `rows` lines, wrapped to `width`.'''
        lines: List[Text] = []
        for msg in reversed(self.messages()):
            who = msg.get("who") or "?"
            kind = ("me" if who.lower() == self.me.lower() else "ai" if msg.get("ai")
                    else "friend" if msg.get("friend") else "host")
            stamp = time.strftime("%H:%M", time.localtime(msg.get("time") or time.time()))
            t = Text.assemble((stamp + " ", "grey42"), (who, NAME_STYLE[kind]), (": ", "grey50"),
                              (msg.get("text") or "", "white"))
            wrapped = t.wrap(Console(width=width, file=io.StringIO()), width)
            lines[:0] = list(wrapped)
            if len(lines) >= rows:
                break
        return lines[-rows:] if rows > 0 else []

    def panel(self, width: int, height: int) -> Panel:
        '''The chat panel, `width` x `height` cells including its border.'''
        inner_w, inner_h = max(4, width - 4), max(1, height - 2)
        foot: List[Text] = []
        if self.error:
            foot.append(Text(f"✖ {self.error}", "bold red", no_wrap=True, overflow="ellipsis"))
        if self.typing:
            shown = self.buffer[-(inner_w - 3):]
            foot.append(Text.assemble(("› ", "bold gold1"), (shown, "bold white"), ("▌", "blink bold gold1")))
        else:
            foot.append(Text.assemble((KEY, "bold black on gold1"), (" type  ", "grey62"),
                                      (KEY, "bold black on gold1"), (" again hides", "grey62"), no_wrap=True,
                                      overflow="ellipsis"))
        body = self._lines(inner_w, inner_h - len(foot) - 1)
        if not self.messages():
            body = [Text("Nobody's said anything yet.", "grey50"), Text("Say hi to the room!", "grey50")]
        filler = [Text("")] * max(0, inner_h - len(foot) - len(body) - 1)
        rule = Text("─" * inner_w, "grey30")
        hint = "Esc stops typing" if self.typing else "everyone in the casino"
        return Panel(Group(*filler, *body, rule, *foot), title="[bold gold1]Casino chat[/]", title_align="left",
                     subtitle=f"[grey50]{hint}[/]", subtitle_align="right", box=box.ROUNDED,
                     border_style="gold1" if self.typing else "grey42", style="on grey11",
                     width=width, height=height, padding=(0, 1))

    def toast_panel(self, width: int) -> Panel:
        msg = self.toast or {}
        more = f"  +{self.unread - 1} more" if self.unread > 1 else ""
        title = msg.get("title") or "💬 chat"
        t = Text.assemble((msg.get("who") or "?", "bold cyan"), (": ", "grey50"), (msg.get("text") or "", "white"))
        t.no_wrap, t.overflow = True, "ellipsis"
        return Panel(t, title=f"[bold gold1]{title}[/]", title_align="left",
                     subtitle=f"[grey50]{KEY} opens{more}[/]", subtitle_align="right", box=box.ROUNDED,
                     border_style="gold1", style="on grey11", width=width, height=3, padding=(0, 1))


def _ansi_rows(renderable, width: int, height: int) -> List[str]:
    con = Console(file=io.StringIO(), width=width, height=height, force_terminal=True, color_system="truecolor",
                  legacy_windows=False, highlight=False)
    con.print(renderable, end="")
    return con.file.getvalue().split("\n")[:height]


class Overlay:
    '''Paints the chat over a game's screen. Install with appearance's stdout wrapper (`attach`).'''

    def __init__(self, chat: Chat):
        self.chat = chat
        cols, rows = shutil.get_terminal_size((80, 24))
        self.screen = Screen(cols, rows)
        self.active = False
        self._shown = None                  # (top, left, width, height) painted last
        self._lock = threading.RLock()
        self._timer: Optional[threading.Timer] = None

    def geometry(self):
        '''Where the panel goes: right edge, under the game's header and above its footer.'''
        cols, rows = self.screen.cols, self.screen.rows
        width = 34 if cols >= 120 else 30 if cols >= 90 else 28
        top = 3 if rows >= 20 else 0
        height = max(6, rows - top - (4 if rows >= 20 else 0))
        return top, max(0, cols - width), min(width, cols), min(height, rows - top)

    def tap(self, text: str) -> None:
        '''The game wrote this: follow it.'''
        with self._lock:
            size = shutil.get_terminal_size((self.screen.cols, self.screen.rows))
            if (size.columns, size.lines) != (self.screen.cols, self.screen.rows):
                self.screen.resize(size.columns, size.lines)
                self._shown = None
            self.screen.feed(text)

    def paint(self) -> str:
        '''What to draw after the game's latest output: the panel, a toast, or what a closed panel covered.'''
        if not self.active:
            return ""
        with self._lock:
            out = ""
            if self.chat.visible:
                top, left, width, height = self.geometry()
                rows = _ansi_rows(self.chat.panel(width, height), width, height)
                want = (top, left, width, height)
            elif self.chat.toast_live() is not None:
                width = min(self.screen.cols, 44 if self.screen.cols >= 100 else 36)
                top, left, height = 0, self.screen.cols - width, 3
                rows = _ansi_rows(self.chat.toast_panel(width), width, height)
                want = (top, left, width, height)
                self._arm_timer()
            else:
                rows, want = [], None
            if self._shown is not None and self._shown != want:
                out += self.screen.region(*self._shown)
            for i, row in enumerate(rows):
                out += f"\x1b[{want[0] + i + 1};{want[1] + 1}H{row}\x1b[0m"
            self._shown = want
            return f"\x1b7{out}\x1b8" if out else ""

    def _arm_timer(self) -> None:
        if self._timer is None or not self._timer.is_alive():
            left = max(0.1, TOAST_S - (time.monotonic() - self.chat.toast_at) + 0.05)
            self._timer = threading.Timer(left, self.repaint)
            self._timer.daemon = True
            self._timer.start()

    def repaint(self) -> None:
        '''Draw the overlay now (a chat message arrived, a toast ran out), outside a game write.'''
        from casino import appearance
        appearance.overlay_write(self)

    def stop(self) -> str:
        '''Leaving the game: forget it (the casino redraws its own screen).'''
        with self._lock:
            self.active, self._shown = False, None
            if self._timer is not None:
                self._timer.cancel()
        return ""


class KeyShim:
    '''For personal machines, which read the terminal themselves: put a pty in front of stdin so the chat sees
    each key first. The game gets a real terminal (it can set cbreak, ask its size); Ctrl-C still interrupts.'''

    def __init__(self, chat: Chat):
        self.chat = chat
        self._real = None

    def __enter__(self):
        import pty
        import termios
        import tty
        self._termios = termios
        self._real = os.dup(0)
        self._saved = termios.tcgetattr(self._real)
        self._master, slave = pty.openpty()
        termios.tcsetattr(slave, termios.TCSANOW, self._saved)
        self._winsize()
        os.dup2(slave, 0)
        os.close(slave)
        raw = termios.tcgetattr(self._real)                # raw input, but output untouched: the game's
        raw[0] &= ~(termios.ICRNL | termios.IXON | termios.INLCR | termios.IGNCR)   # screen still
        raw[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)  # goes to this tty
        raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
        termios.tcsetattr(self._real, termios.TCSANOW, raw)
        _ = tty
        self._stop_r, self._stop_w = os.pipe()
        self._thread = threading.Thread(target=self._pump, name="chat-keys", daemon=True)
        self._thread.start()
        return self

    def _winsize(self) -> None:
        import fcntl
        import struct
        import termios
        try:
            packed = fcntl.ioctl(1, termios.TIOCGWINSZ, b"\0" * 8)
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, packed)
        except OSError:
            pass
        _ = struct

    def _pump(self) -> None:
        import select
        import signal
        termios = self._termios
        while True:
            try:
                ready, _, _ = select.select([self._real, self._master, self._stop_r], [], [], 0.5)
            except (OSError, ValueError):
                return
            if self._stop_r in ready:
                return
            if self._master in ready:                    # echo the game didn't turn off: drop it
                try:
                    os.read(self._master, 4096)
                except OSError:
                    pass
            if self._real in ready:
                try:
                    data = os.read(self._real, 1024)
                except OSError:
                    return
                if not data:
                    return
                self._winsize()
                data = self.chat.filter_keys(data)
                try:
                    lflag = termios.tcgetattr(0)[3]
                except termios.error:
                    lflag = termios.ISIG
                if lflag & termios.ISIG and b"\x03" in data:
                    data = data.replace(b"\x03", b"")
                    os.kill(os.getpid(), signal.SIGINT)
                if data:
                    try:
                        os.write(self._master, data)
                    except OSError:
                        return

    def __exit__(self, *exc):
        termios = self._termios
        os.write(self._stop_w, b"x")
        self._thread.join(timeout=1)
        os.dup2(self._real, 0)
        termios.tcsetattr(0, termios.TCSADRAIN, self._saved)
        for fd in (self._real, self._master, self._stop_r, self._stop_w):
            try:
                os.close(fd)
            except OSError:
                pass
        return False
