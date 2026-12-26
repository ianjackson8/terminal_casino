'''
A small terminal screen model (2.2): it follows what a game writes to the terminal, so the casino can draw
over part of the screen (the chat panel) and later put back exactly what was underneath.

It understands what Rich and the games send: printable text (wide characters too), CR/LF/BS/TAB,
cursor moves (CUP/HVP, CUU/CUD/CUF/CUB, CHA, VPA), erases (EL, ED), SGR colours, DECSC/DECRC, and the
alternate screen. Anything else is skipped. It never writes to the terminal itself.

Author: Ian Jackson
'''

from __future__ import annotations

from typing import List, Tuple

from rich.cells import get_character_cell_size

Cell = Tuple[str, str]          # (text, SGR params in force, e.g. "1;38;2;10;20;30"); "" text = right half of a wide char
BLANK: Cell = (" ", "")


class Screen:
    def __init__(self, cols: int = 80, rows: int = 24):
        self.cols, self.rows = max(1, cols), max(1, rows)
        self.grid: List[List[Cell]] = [[BLANK] * self.cols for _ in range(self.rows)]
        self.x = self.y = 0
        self.sgr = ""
        self._wrap = False                  # wrote into the last column: the next character wraps first
        self._saved = (0, 0, "")
        self._pending = ""                  # an escape sequence split across writes

    # -- size --
    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(1, cols), max(1, rows)
        grid = [row[:cols] + [BLANK] * max(0, cols - len(row)) for row in self.grid[:rows]]
        grid += [[BLANK] * cols for _ in range(rows - len(grid))]
        self.grid, self.cols, self.rows = grid, cols, rows
        self.x, self.y = min(self.x, cols - 1), min(self.y, rows - 1)
        self._wrap = False

    def clear(self) -> None:
        self.grid = [[BLANK] * self.cols for _ in range(self.rows)]

    # -- input --
    def feed(self, text: str) -> None:
        text = self._pending + text
        self._pending = ""
        i, n = 0, len(text)
        while i < n:
            ch = text[i]
            if ch == "\x1b":
                end = self._escape(text, i)
                if end is None:                 # incomplete: keep it for the next write
                    self._pending = text[i:]
                    return
                i = end
                continue
            i += 1
            if ch == "\r":
                self.x, self._wrap = 0, False
            elif ch == "\n":                    # the tty's ONLCR turns a program's \n into \r\n
                self.x = 0
                self._linefeed()
            elif ch == "\b":
                self.x, self._wrap = max(0, self.x - 1), False
            elif ch == "\t":
                self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)
            elif ch < " " or ch == "\x7f":
                continue
            else:
                self._put(ch)

    def _linefeed(self) -> None:
        self._wrap = False
        if self.y >= self.rows - 1:
            self.grid.pop(0)
            self.grid.append([BLANK] * self.cols)
        else:
            self.y += 1

    def _put(self, ch: str) -> None:
        width = get_character_cell_size(ch)
        if width == 0:                          # combining mark: join it to the cell before
            if self.x > 0:
                t, s = self.grid[self.y][self.x - 1]
                self.grid[self.y][self.x - 1] = (t + ch, s)
            return
        if self._wrap or self.x + width > self.cols:
            self.x = 0
            self._linefeed()
        row = self.grid[self.y]
        row[self.x] = (ch, self.sgr)
        if width == 2 and self.x + 1 < self.cols:
            row[self.x + 1] = ("", self.sgr)
        if self.x + width >= self.cols:
            self.x, self._wrap = self.cols - 1, True
        else:
            self.x += width

    def _escape(self, text: str, i: int):
        '''Handle the escape sequence at text[i]; return the index after it, or None if it's incomplete.'''
        if i + 1 >= len(text):
            return None
        kind = text[i + 1]
        if kind == "[":
            j = i + 2
            while j < len(text) and not ("\x40" <= text[j] <= "\x7e"):
                j += 1
            if j >= len(text):
                return None
            self._csi(text[i + 2:j], text[j])
            return j + 1
        if kind == "]":                         # OSC: up to BEL or ST
            j = i + 2
            while j < len(text):
                if text[j] == "\x07":
                    return j + 1
                if text[j] == "\x1b" and j + 1 < len(text) and text[j + 1] == "\\":
                    return j + 2
                j += 1
            return None
        if kind in "()*+":                      # charset designation: ESC ( B
            return i + 3 if i + 2 < len(text) else None
        if kind == "7":
            self._saved = (self.x, self.y, self.sgr)
        elif kind == "8":
            self.x, self.y, self.sgr = self._saved
            self._wrap = False
        elif kind == "c":
            self.clear()
            self.x = self.y = 0
            self.sgr = ""
        return i + 2

    def _csi(self, params: str, final: str) -> None:
        private = params.startswith("?")
        nums = [int(p) if p.isdigit() else 0 for p in params.lstrip("?").split(";")] if params.lstrip("?") else []
        a = nums[0] if nums else 0
        if private:
            if final in "hl" and a in (47, 1047, 1049):
                self.clear()
                if final == "h":
                    self.x = self.y = 0
            return
        if final in "Hf":
            row = nums[0] if len(nums) > 0 and nums[0] else 1
            col = nums[1] if len(nums) > 1 and nums[1] else 1
            self.y, self.x = min(self.rows, row) - 1, min(self.cols, col) - 1
            self._wrap = False
        elif final == "A":
            self.y, self._wrap = max(0, self.y - max(1, a)), False
        elif final == "B":
            self.y, self._wrap = min(self.rows - 1, self.y + max(1, a)), False
        elif final == "C":
            self.x, self._wrap = min(self.cols - 1, self.x + max(1, a)), False
        elif final == "D":
            self.x, self._wrap = max(0, self.x - max(1, a)), False
        elif final == "E":
            self.x, self.y, self._wrap = 0, min(self.rows - 1, self.y + max(1, a)), False
        elif final == "F":
            self.x, self.y, self._wrap = 0, max(0, self.y - max(1, a)), False
        elif final == "G":
            self.x, self._wrap = min(self.cols, max(1, a)) - 1, False
        elif final == "d":
            self.y, self._wrap = min(self.rows, max(1, a)) - 1, False
        elif final == "K":
            row = self.grid[self.y]
            lo, hi = {0: (self.x, self.cols), 1: (0, self.x + 1), 2: (0, self.cols)}.get(a, (self.x, self.cols))
            for c in range(lo, hi):
                row[c] = (" ", self.sgr)
        elif final == "J":
            if a == 2 or a == 3:
                self.grid = [[(" ", self.sgr)] * self.cols for _ in range(self.rows)]
            elif a == 1:
                for r in range(self.y):
                    self.grid[r] = [(" ", self.sgr)] * self.cols
                for c in range(self.x + 1):
                    self.grid[self.y][c] = (" ", self.sgr)
            else:
                for c in range(self.x, self.cols):
                    self.grid[self.y][c] = (" ", self.sgr)
                for r in range(self.y + 1, self.rows):
                    self.grid[r] = [(" ", self.sgr)] * self.cols
        elif final == "m":
            self._sgr(params)

    def _sgr(self, params: str) -> None:
        if params in ("", "0"):
            self.sgr = ""
            return
        parts = params.split(";")
        if parts[0] in ("0", ""):                # "0;1;31": a reset, then the rest
            self.sgr = ""
            parts = parts[1:]
        if parts:
            self.sgr = f"{self.sgr};{';'.join(parts)}" if self.sgr else ";".join(parts)
            if len(self.sgr) > 120:             # keep it bounded: later codes win anyway
                self.sgr = self.sgr[-120:].split(";", 1)[-1]

    # -- output --
    def region(self, top: int, left: int, width: int, height: int) -> str:
        '''ANSI that repaints rows top..top+height-1, columns left..left+width-1 (0-based) as the game left
        them. The caller saves and restores the cursor around it.'''
        out = []
        for r in range(max(0, top), min(self.rows, top + height)):
            lo, hi = max(0, left), min(self.cols, left + width)
            out.append(f"\x1b[{r + 1};{lo + 1}H\x1b[0m")
            row, style = self.grid[r], None
            c = lo
            if c < hi and row[c][0] == "":       # starting on the right half of a wide character
                out.append(" ")
                c += 1
            while c < hi:
                text, s = row[c]
                if text == "":
                    c += 1
                    continue
                if get_character_cell_size(text[0]) == 2 and c + 1 >= hi:
                    text = " "                   # a wide character cut by the edge
                if s != style:
                    out.append(f"\x1b[0;{s}m" if s else "\x1b[0m")
                    style = s
                out.append(text)
                c += 1
            out.append("\x1b[0m")
        return "".join(out)
