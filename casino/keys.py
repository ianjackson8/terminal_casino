'''Terminal bytes to key names, the same names the casino's own screens use (2.0 shared tables).

"up" "down" "left" "right" "enter" "esc" "tab" "backspace", " " for space, and any other printable
character as itself. Unknown escape sequences (function keys, mouse) are dropped.
'''

from typing import List, Tuple

ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}


def decode(data: bytes) -> Tuple[List[str], bytes]:
    '''Keys in `data`, and any incomplete trailing bytes to prepend to the next chunk.'''
    keys: List[str] = []
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b == 0x1B:
            if i + 1 >= n:
                keys.append("esc")
                i += 1
                continue
            nxt = data[i + 1]
            if nxt in (0x5B, 0x4F):                 # ESC [ … or ESC O …: a sequence
                j = i + 2
                while j < n and not 0x40 <= data[j] <= 0x7E:
                    j += 1
                if j >= n:
                    return keys, data[i:]           # cut mid-sequence: wait for the rest
                final = chr(data[j])
                if j == i + 2 and final in ARROWS:
                    keys.append(ARROWS[final])
                i = j + 1
                continue
            keys.append("esc")
            i += 1
            continue
        if b == 0x09:
            keys.append("tab")
        elif b in (0x0D, 0x0A):
            keys.append("enter")
        elif b in (0x7F, 0x08):
            keys.append("backspace")
        elif b < 0x20:
            pass                                    # other control keys
        elif b < 0x80:
            keys.append(chr(b))
        else:
            extra = 1 if b >> 5 == 0b110 else 2 if b >> 4 == 0b1110 else 3 if b >> 3 == 0b11110 else 0
            if i + extra >= n:
                return keys, data[i:]
            keys.append(data[i:i + 1 + extra].decode("utf-8", errors="ignore"))
            i += 1 + extra
            continue
        i += 1
    return keys, b""
