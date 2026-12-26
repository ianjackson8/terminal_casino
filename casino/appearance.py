'''
Appearance: make every screen (the casino's and every game's) look right on the terminal it's shown on.

Everything a session prints goes through `ColorFilter` on its way to the terminal (`install()` wraps
sys.stdout), which rewrites colour codes (SGR) and nothing else:

  - **Colour depth.** Colours the terminal can't show are converted: 24-bit to 256 colours, or to the 16
    standard ones. (Shared tables draw in 24-bit for everyone; a terminal without 24-bit support would
    misread `ESC[48;2;11;61;46m`, the felt, as background 46: cyan.)
  - **Dark:** the casino's dark background is painted behind everything that has no background of its
    own, with light default text, so a light terminal profile looks the way the games were designed.
  - **Light:** the terminal's own light background stays; text drawn on it that's too light to read
    there (white, light greys, gold) is darkened, keeping its hue. Anything on a background of its own
    (the felt, cards, chips, buttons) is left alone.
  - **Auto:** Light on a light terminal, unchanged on a dark one. The terminal's background comes from
    asking it (OSC 11), else from $COLORFGBG; unknown counts as dark.

Settings: `appearance` = auto | dark | light (the host's in game_settings.json; a friend's in their profile).

Author: Ian Jackson
'''
from __future__ import annotations

import codecs
import threading
import colorsys
import os
import re
import select
import sys
import time
from functools import lru_cache
from typing import List, Optional, Tuple

CHOICES = ("auto", "dark", "light")
PAINT = (18, 20, 19)          # the dark background painted in Dark mode (≈ 256-colour 233)
PAINT_FG = (208, 208, 208)    # default text on it (≈ 252)

Color = Optional[Tuple]       # None (terminal default), ("n", 0-15), ("x", 0-255) or ("rgb", r, g, b)

# xterm's colours for the 16 standard ones: only used to judge how light a colour is
_STD = [(0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238), (205, 0, 205), (0, 205, 205),
        (229, 229, 229), (127, 127, 127), (255, 0, 0), (0, 255, 0), (255, 255, 0), (92, 92, 255),
        (255, 0, 255), (0, 255, 255), (255, 255, 255)]


def _rgb_of(c: Color) -> Tuple[int, int, int]:
    if c[0] == "rgb":
        return c[1], c[2], c[3]
    n = c[1]
    if c[0] == "n" or n < 16:
        return _STD[n]
    if n < 232:
        n -= 16
        steps = (0, 95, 135, 175, 215, 255)
        return steps[n // 36], steps[(n // 6) % 6], steps[n % 6]
    v = 8 + (n - 232) * 10
    return v, v, v


def _lin(v: float) -> float:
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def luminance(rgb) -> float:
    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def is_light(rgb) -> bool:
    return luminance(rgb) > 0.4


@lru_cache(maxsize=4096)
def _is_light_color(c: Color) -> bool:
    return is_light(_rgb_of(c))


@lru_cache(maxsize=4096)
def _darken(c: Color) -> Color:
    '''Text colour for a light background: light colours get darker (the lightest the darkest), hue kept.'''
    rgb = _rgb_of(c)
    y = luminance(rgb)
    if y <= 0.25:
        return c
    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
    target = 0.25 - 0.14 * (y - 0.25) / 0.75          # luminance 1.0 → 0.11 (6:1 on white), 0.25 stays
    lo, hi = 0.0, l
    for _ in range(18):                                # find the lightness that gives that luminance
        mid = (lo + hi) / 2
        if luminance(tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, mid, s))) > target:
            hi = mid
        else:
            lo = mid
    r, g, b = (round(v * 255) for v in colorsys.hls_to_rgb(h, lo, s))
    return ("rgb", r, g, b)


@lru_cache(maxsize=4096)
def _downgrade(c: Color, depth: str) -> Color:
    from rich.color import Color as RichColor, ColorSystem
    if c is None or depth == "truecolor" or c[0] == "n":
        return c
    if c[0] == "x" and depth == "256":
        return c
    rc = RichColor.from_rgb(*c[1:]) if c[0] == "rgb" else RichColor.from_ansi(c[1])
    if depth == "256":
        return ("x", rc.downgrade(ColorSystem.EIGHT_BIT).number)
    return ("n", rc.downgrade(ColorSystem.STANDARD).number)


def _codes(c: Color, bg: bool) -> List[str]:
    if c is None:
        return ["49" if bg else "39"]
    if c[0] == "n":
        n = c[1]
        return [str((40 if bg else 30) + n if n < 8 else (100 if bg else 90) + n - 8)]
    if c[0] == "x":
        return ["48" if bg else "38", "5", str(c[1])]
    return ["48" if bg else "38", "2", str(c[1]), str(c[2]), str(c[3])]


_SET = {1: "1", 2: "2", 3: "3", 4: "4", 5: "5", 7: "7", 8: "8", 9: "9", 51: "51", 52: "52", 53: "53"}
_CLEAR = {21: ("4",), 22: ("1", "2"), 23: ("3",), 24: ("4",), 25: ("5",), 27: ("7",), 28: ("8",), 29: ("9",),
          54: ("51", "52"), 55: ("53",)}
_ESC = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


class ColorFilter:
    '''Rewrites the SGR codes in a stream of terminal text. feed() keeps an incomplete escape for later.'''

    def __init__(self, depth: str = "truecolor", mode: str = "plain"):
        self.depth = depth                 # what the terminal shows: truecolor | 256 | standard
        self.mode = mode                   # plain | dark (paint) | light (darken text on default bg)
        self.fg: Color = None
        self.bg: Color = None
        self.attrs: dict = {}              # code -> True, in the order set
        self._held = ""
        self._started = False

    def set_mode(self, mode: str) -> str:
        '''Change the mode; returns codes to write so what follows (and erased areas) use it.'''
        if mode == self.mode:
            return ""
        self.mode = mode
        return self._sgr() if mode != "plain" or self._started else ""

    def feed(self, text: str) -> str:
        text = self._held + text
        self._held = ""
        out = []
        if not self._started and self.mode == "dark":
            out.append(self._sgr())
        self._started = True
        pos = 0
        for m in _ESC.finditer(text):
            out.append(text[pos:m.start()])
            seq = m.group(0)
            if seq.startswith("\x1b[") and seq.endswith("m"):
                self._apply(seq[2:-1])
                out.append(self._sgr())
            else:
                out.append(seq)
            pos = m.end()
        rest = text[pos:]
        cut = rest.rfind("\x1b")
        if cut != -1 and len(rest) - cut < 64:        # an escape that hasn't finished arriving
            self._held, rest = rest[cut:], rest[:cut]
        out.append(rest)
        return "".join(out)

    def _apply(self, body: str) -> None:
        parts = [p for p in re.split(r"[;:]", body)] if body else ["0"]
        i = 0
        while i < len(parts):
            try:
                n = int(parts[i] or 0)
            except ValueError:
                i += 1
                continue
            if n == 0:
                self.fg = self.bg = None
                self.attrs = {}
            elif n in _SET:
                self.attrs[_SET[n]] = True
            elif n in _CLEAR:
                for code in _CLEAR[n]:
                    self.attrs.pop(code, None)
            elif 30 <= n <= 37:
                self.fg = ("n", n - 30)
            elif 90 <= n <= 97:
                self.fg = ("n", n - 90 + 8)
            elif 40 <= n <= 47:
                self.bg = ("n", n - 40)
            elif 100 <= n <= 107:
                self.bg = ("n", n - 100 + 8)
            elif n == 39:
                self.fg = None
            elif n == 49:
                self.bg = None
            elif n in (38, 48) and i + 1 < len(parts):
                kind = parts[i + 1]
                color = None
                if kind == "5" and i + 2 < len(parts):
                    color = ("x", int(parts[i + 2] or 0) % 256)
                    i += 2
                elif kind == "2" and i + 4 < len(parts):
                    color = ("rgb",) + tuple(max(0, min(255, int(v or 0))) for v in parts[i + 2:i + 5])
                    i += 4
                if color is not None:
                    if n == 38:
                        self.fg = color
                    else:
                        self.bg = color
            i += 1

    def _sgr(self) -> str:
        fg, bg = self.fg, self.bg
        if self.mode == "dark":
            if bg is None:
                bg = ("rgb",) + PAINT
                if fg is None:
                    fg = ("rgb",) + PAINT_FG
        elif self.mode == "light" and bg is None and fg is not None and "7" not in self.attrs:
            fg = _darken(fg)
        if self.mode != "plain" and fg is None and bg is not None and not _is_light_color(bg):
            fg = ("rgb",) + PAINT_FG        # the games' default text is light: keep it so on their own dark backgrounds
        codes = ["0"] + list(self.attrs) + _codes(_downgrade(fg, self.depth), False) + \
            _codes(_downgrade(bg, self.depth), True)
        return "\x1b[" + ";".join(c for c in codes if c not in ("39", "49")) + "m"


#== Wrapping stdout ==#

class _Buffer:
    '''sys.stdout.buffer for the filtered stream: bytes in, decoded and filtered.'''

    def __init__(self, owner: "FilteredStdout"):
        self._owner = owner
        self._decode = codecs.getincrementaldecoder("utf-8")("replace")

    def write(self, data: bytes) -> int:
        self._owner.write(self._decode.decode(bytes(data)))
        return len(data)

    def flush(self) -> None:
        self._owner.flush()


class FilteredStdout:
    def __init__(self, real, flt: ColorFilter):
        self._real, self.filter = real, flt
        self.buffer = _Buffer(self)
        self.overlay = None                  # 2.2: casino.chat.Overlay while a game has the screen
        self._lock = threading.RLock()

    def write(self, text: str) -> int:
        with self._lock:
            out = self.filter.feed(text)
            ov = self.overlay
            if ov is not None and ov.active:
                ov.tap(text)
                extra = ov.paint()
                if extra:
                    out += self._side(extra)
            if out:
                self._real.buffer.write(out.encode("utf-8", "replace"))
        return len(text)

    def overlay_now(self) -> None:
        """Draw the overlay outside a game write (a chat message came in)."""
        with self._lock:
            ov = self.overlay
            if ov is None or not ov.active:
                return
            extra = ov.paint()
            if extra:
                self._real.buffer.write(self._side(extra).encode("utf-8", "replace"))
                self._real.flush()

    def _side(self, extra: str) -> str:
        """Filter text drawn beside the game's own (wrapped in DECSC/DECRC) without disturbing the state the
        game's stream is in: its colours, and any half-arrived escape it's in the middle of."""
        f = self.filter
        state = (f.fg, f.bg, dict(f.attrs), f._held)
        f._held = ""
        try:
            return f.feed(extra)
        finally:
            f.fg, f.bg, f.attrs, f._held = state

    def flush(self) -> None:
        self._real.flush()

    def set_mode(self, mode: str) -> None:
        codes = self.filter.set_mode(mode)
        if codes:
            self._real.buffer.write(codes.encode())
            self._real.flush()

    def restore(self) -> None:
        self._real.buffer.write(b"\x1b[0m")
        self._real.flush()

    def __getattr__(self, name):           # isatty, fileno, encoding, errors…
        return getattr(self._real, name)


def color_depth() -> str:
    '''What this terminal shows, as Rich detects it from TERM/COLORTERM: truecolor | 256 | standard.'''
    from rich.console import Console
    cs = Console(file=sys.__stdout__, force_terminal=True).color_system
    return {"truecolor": "truecolor", "256": "256"}.get(cs or "", "standard")


def query_background(timeout: float = 0.25) -> Optional[Tuple[int, int, int]]:
    '''Ask the terminal for its background colour (OSC 11). None if it doesn't answer.'''
    try:
        import termios
        import tty
        fd_in, fd_out = sys.stdin.fileno(), sys.stdout.fileno()
        if not (os.isatty(fd_in) and os.isatty(fd_out)):
            return None
        old = termios.tcgetattr(fd_in)
    except (ImportError, OSError, ValueError, AttributeError):
        return None
    reply = b""
    try:
        tty.setcbreak(fd_in)
        os.write(fd_out, b"\x1b]11;?\x07\x1b[c")       # the device-attributes query always gets an answer
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd_in], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                break
            reply += os.read(fd_in, 256)
            if re.search(rb"\x1b\[\?[0-9;]*c", reply):   # the DA answer comes after any OSC 11 answer
                break
    except OSError:
        return None
    finally:
        termios.tcsetattr(fd_in, termios.TCSADRAIN, old)
    return parse_osc11(reply)


def parse_osc11(reply: bytes) -> Optional[Tuple[int, int, int]]:
    m = re.search(rb"\]11;rgba?:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", reply)
    if not m:
        return None
    return tuple(int(v[:2].ljust(2, b"0"), 16) for v in m.groups())


def env_background() -> Optional[Tuple[int, int, int]]:
    '''$CASINO_TERM_BG (#rrggbb, passed on for friends' sessions), else $COLORFGBG ("fg;bg").'''
    given = os.environ.get("CASINO_TERM_BG", "")
    if re.fullmatch(r"#[0-9a-fA-F]{6}", given):
        return tuple(int(given[i:i + 2], 16) for i in (1, 3, 5))
    fgbg = os.environ.get("COLORFGBG", "").split(";")
    if len(fgbg) >= 2 and fgbg[-1].isdigit():
        n = int(fgbg[-1])
        return _STD[n] if n < 16 else None
    return None


def hex_of(rgb) -> str:
    return "#%02x%02x%02x" % tuple(rgb)


def resolve(choice: str, background) -> str:
    '''The filter mode for a setting and the terminal's background.'''
    choice = choice if choice in CHOICES else "auto"
    if choice == "auto":
        return "light" if background is not None and is_light(background) else "plain"
    return choice


_installed: Optional[FilteredStdout] = None
_background = None


def install(choice: str = "auto", background=None) -> FilteredStdout:
    '''Wrap sys.stdout so everything printed from here on goes through the filter.'''
    global _installed, _background
    _background = background
    if _installed is None:
        _installed = FilteredStdout(sys.stdout, ColorFilter(color_depth(), resolve(choice, background)))
        sys.stdout = _installed
    else:
        _installed.set_mode(resolve(choice, background))
    return _installed


def overlay_write(overlay) -> None:
    """The chat overlay wants to draw now."""
    if _installed is not None and _installed.overlay is overlay:
        _installed.overlay_now()


def set_overlay(overlay) -> bool:
    """Paint `overlay` over whatever games write from now on (None stops). False without the wrapper."""
    if _installed is None:
        return False
    with _installed._lock:
        _installed.overlay = overlay
    return True


def apply(choice: str) -> None:
    '''The appearance setting changed: use it from the next frame.'''
    if _installed is not None:
        _installed.set_mode(resolve(choice, _background))


def describe(choice: str) -> str:
    bg = "light" if _background is not None and is_light(_background) else (
        "dark" if _background is not None else "unknown (treated as dark)")
    return f"{choice} · your terminal's background is {bg}"
