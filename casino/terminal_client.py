'''
python main.py --join [address[:port]] [code]: a friend's window onto the host's casino (casino 2.0).

The House runs a full casino session for the friend; this client just shows it: the session's screen
comes down as terminal bytes, and keys and window-size changes go up. If the connection drops, it
reconnects to the same session for up to two minutes.
'''

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import struct
import sys
import termios
import time
import tty
from typing import List, Optional, Tuple

from casino.house import GUEST_PORT, RESUME_S

USAGE = "python main.py --join [address[:port]] [code]     e.g. --join 192.168.1.20 K7P-Q2M"


def parse(args: List[str]) -> Tuple[str, int, Optional[str]]:
    host, port, code = "127.0.0.1", GUEST_PORT, None
    rest = [a for a in args if a]
    if rest and ("." in rest[0] or ":" in rest[0] or rest[0] == "localhost"):
        addr = rest.pop(0)
        if addr.count(":") == 1:
            addr, p = addr.split(":")
            port = int(p)
        host = addr or host
    if rest:
        code = rest.pop(0)
    return host, port, code


def frame(kind: bytes, data: bytes) -> bytes:
    return kind + struct.pack(">H", len(data)) + data


class Gone(Exception):
    def __init__(self, why: str, final: bool = False):
        super().__init__(why)
        self.final = final


def _saved_path():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "run" / "joined.json"


def saved_token(host: str, port: int) -> Optional[str]:
    try:
        return json.loads(_saved_path().read_text()).get(f"{host}:{port}")
    except (OSError, ValueError):
        return None


def save_token(host: str, port: int, token: Optional[str]) -> None:
    path = _saved_path()
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        data = {}
    if token:
        data[f"{host}:{port}"] = token
    else:
        data.pop(f"{host}:{port}", None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        os.chmod(path, 0o600)
    except OSError:
        pass


def terminal_info() -> dict:
    '''What this terminal is, so the friend's session (in a pty on the host) draws for it: its colour
    support and its background colour (for Appearance: Auto).'''
    from casino import appearance
    bg = appearance.query_background() or appearance.env_background()
    info = {"term": os.environ.get("TERM") or "xterm-256color", "colorterm": os.environ.get("COLORTERM", "")}
    if bg is not None:
        info["bg"] = appearance.hex_of(bg)
    return info


def connect(host: str, port: int, hello: dict) -> Tuple[socket.socket, dict]:
    sock = socket.create_connection((host, port), timeout=8)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)     # notice a vanished network, not just a close
    for opt, val in (("TCP_KEEPALIVE", 10), ("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, opt):
            sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), val)
    sock.sendall((json.dumps(hello) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise Gone("the casino hung up")
        buf += chunk
    line, rest = buf.split(b"\n", 1)
    reply = json.loads(line)
    if not reply.get("ok"):
        sock.close()
        raise Gone(reply.get("error") or "refused", final=True)
    sock.settimeout(None)
    return sock, {**reply, "early": rest}


def size() -> Tuple[int, int]:
    s = shutil.get_terminal_size((80, 24))
    return s.columns, s.lines


def pump(sock: socket.socket, early: bytes) -> None:
    '''Show the session; send keys and resizes. Returns when the session ends; raises Gone on a drop.'''
    out = sys.stdout.buffer
    if early:
        out.write(early)
        out.flush()
    fd = sys.stdin.fileno()
    resized = [False]
    old_winch = signal.signal(signal.SIGWINCH, lambda *_: resized.__setitem__(0, True))
    try:
        while True:
            if resized[0]:
                resized[0] = False
                cols, rows = size()
                sock.sendall(frame(b"r", json.dumps({"cols": cols, "rows": rows}).encode()))
            try:
                ready, _, _ = select.select([sock, fd], [], [], 0.25)
            except InterruptedError:
                continue
            if sock in ready:
                try:
                    data = sock.recv(65536)
                except OSError as err:
                    raise Gone(str(err))
                if not data:
                    raise Gone("connection closed")
                out.write(data)
                out.flush()
            if fd in ready:
                keys = os.read(fd, 1024)
                if not keys:
                    return
                for i in range(0, len(keys), 60000):
                    sock.sendall(frame(b"k", keys[i:i + 60000]))
    finally:
        signal.signal(signal.SIGWINCH, old_winch)


def main(args: List[str]) -> int:
    try:
        host, port, code = parse(args)
    except ValueError:
        print(USAGE)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("--join needs a terminal.")
        return 2
    cols, rows = size()
    term = terminal_info()
    sock = reply = None
    token = saved_token(host, port)
    if token:                    # this window closed mid-visit: pick the same session back up
        try:
            sock, reply = connect(host, port, {"op": "hello", "resume": token, "cols": cols, "rows": rows, **term})
        except (Gone, OSError):
            save_token(host, port, None)
    if sock is None and not code:
        try:
            code = input(f"Join code (shown in the host's lobby){' for ' + host if host != '127.0.0.1' else ''}: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
    try:
        if sock is None:
            sock, reply = connect(host, port, {"op": "hello", "code": code, "cols": cols, "rows": rows, **term})
    except Gone as err:
        print(f"Couldn't join: {err}.")
        return 1
    except OSError as err:
        print(f"Couldn't reach a casino at {host}:{port} ({err.strerror or err}). "
              "Is it running, with 'Friends on network' on in its Settings?")
        return 1

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    token, early = reply["resume"], reply.get("early", b"")
    save_token(host, port, token)
    why = None
    try:
        tty.setraw(fd)
        while True:
            try:
                pump(sock, early)
                break                                # our own stdin closed
            except Gone as err:
                try:
                    sock.close()
                except OSError:
                    pass
                if str(err) == "connection closed":
                    break                            # the session ended: we cashed out, or the casino closed
                sock, early = reconnect(host, port, token)
                if sock is None:
                    why = "lost the connection to the casino"
                    break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\x1b[?1049l\x1b[?25h\x1b[0m\r\n")    # leave the alt screen, show the cursor
        sys.stdout.flush()
    if why is None:
        save_token(host, port, None)            # the visit is over: next time starts fresh
    print(f"{why}." if why else "Left the casino.")
    return 0 if why is None else 1


def reconnect(host: str, port: int, token: str):
    deadline = time.monotonic() + RESUME_S
    note = "\r\n\x1b[33m  Lost the connection: reconnecting…\x1b[0m\r\n"
    sys.stdout.write(note)
    sys.stdout.flush()
    while time.monotonic() < deadline:
        cols, rows = size()
        try:
            return connect(host, port, {"op": "hello", "resume": token, "cols": cols, "rows": rows, **term})[0], b""
        except Gone as err:
            if err.final:
                return None, b""
        except OSError:
            pass
        time.sleep(2)
    return None, b""
