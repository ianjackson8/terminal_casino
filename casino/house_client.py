'''
A casino session's link to the House (casino/house.py): start it if it isn't running, stay attached
(that connection is this session's presence), claim the profile, say where we are, hear who else is here.
'''

from __future__ import annotations

import itertools
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from casino.house import running_house


class HouseError(Exception):
    pass


def start_house(root: Path) -> dict:
    '''The running House's info, starting one in the background (--serve --auto) if there isn't one.'''
    run_dir = root / "run"
    info = running_house(run_dir)
    if info is not None:
        return info
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / "house.log", "a") as log:
        subprocess.Popen([sys.executable, str(root / "main.py"), "--serve", "--auto"], cwd=root,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        time.sleep(0.1)
        info = running_house(run_dir)
        if info is not None:
            return info
    raise HouseError("the casino's House didn't start; see run/house.log")


class HouseLink:
    def __init__(self, info: dict, role: str, session: Optional[str] = None):
        self.info, self.role = info, role
        self.people: List[dict] = []
        self.agents: List[list] = []             # Claude players: [label, balance, where]
        self.pending: List[dict] = []            # joins waiting for the host's OK
        self.tables: Dict[str, list] = {}        # running shared tables: {table id: [seats taken, max]}
        self.chat: List[dict] = []               # 2.2: the public chat room, newest last
        self.on_chat: Callable[[dict], None] = lambda msg: None
        self.on_gift: Callable[[str, float], None] = lambda sender, amount: None
        self.on_settle: Callable[[float, str], None] = lambda net, note: None
        self.join: Optional[str] = None
        self.code: Optional[str] = None
        self.on_change: Callable[[], None] = lambda: None
        self.on_closing: Callable[[], None] = lambda: None
        self._ids = itertools.count(1)
        self._pending = {}
        self._lock = threading.Lock()
        self._sock = socket.create_connection(("127.0.0.1", int(info["port"])), timeout=5)
        self._sock.settimeout(None)
        self._r = self._sock.makefile("rb")
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        result = self._call("attach", role=role, session=session, pid=os.getpid())
        self.session = result["session"]
        self._take(result)

    # ---- calls ----

    def claim(self, name: str, takeover: bool = False):
        '''Open `name` in this session: (None, False) if that's fine, else (why not, whether this session may
        take over the one holding it: their own dropped connection).'''
        r = self._call("claim", args={"name": name, "takeover": takeover}, timeout=15)
        return (None, False) if r.get("ok") else (r.get("why", "that profile is in use"), bool(r.get("takeover")))

    def release(self) -> None:
        self._try("release")

    def where(self, where: str, table_id: Optional[str] = None) -> None:
        self._try("where", args={"where": where, "table_id": table_id})

    def reload(self) -> dict:
        r = self._call("reload")
        self.join = r.get("join")
        return r

    def sit(self, table_id: str, name: str, balance: float, size, options: dict = None) -> "SeatLink":
        '''Sit at a shared table: a new connection that carries this seat's screen and keys.'''
        sock = socket.create_connection(("127.0.0.1", int(self.info["port"])), timeout=10)
        sock.sendall((json.dumps({"token": self.info["token"], "op": "sit", "session": self.session,
                                  "table_id": table_id, "name": name, "balance": balance,
                                  "cols": size[0], "rows": size[1], "options": options or {}}) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise HouseError("the House hung up")
            buf += chunk
        line, rest = buf.split(b"\n", 1)
        reply = json.loads(line)
        if not reply.get("ok"):
            sock.close()
            raise HouseError(reply.get("error") or "couldn't sit down")
        sock.settimeout(None)
        return SeatLink(sock, rest)

    def say(self, text: str) -> Optional[str]:
        """Post to the public chat room. None if it went, else why not."""
        try:
            self._call("chat", args={"text": text})
        except HouseError as err:
            return str(err)
        return None

    def give(self, to: str, amount: float) -> Optional[str]:
        """Send money to someone in the casino. None once it's delivered, else why not."""
        try:
            self._call("give", args={"to": to, "amount": amount})
        except HouseError as err:
            return str(err)
        return None

    def approve(self, player_id: str, yes: bool) -> None:
        self._try("approve", args={"id": player_id, "yes": yes})

    def close_casino(self) -> None:
        self._call("close")

    def others(self) -> List[dict]:
        return [p for p in self.people if p.get("session") != self.session]

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)     # the reader's file keeps the socket open otherwise
            self._sock.close()
        except OSError:
            pass

    # ---- plumbing ----

    def _try(self, op: str, **kw) -> Optional[dict]:
        try:
            return self._call(op, **kw)
        except HouseError:
            return None

    def _call(self, op: str, timeout: float = 5.0, **kw) -> dict:
        rid = next(self._ids)
        box = {"event": threading.Event()}
        with self._lock:
            self._pending[rid] = box
        try:
            self._sock.sendall((json.dumps({"token": self.info["token"], "id": rid, "op": op, **kw}) + "\n").encode())
        except OSError as err:
            raise HouseError(f"lost the House: {err}") from err
        if not box["event"].wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            raise HouseError(f"the House didn't answer {op}")
        reply = box["reply"]
        if not reply.get("ok"):
            raise HouseError(reply.get("error") or "refused")
        return reply.get("result") or {}

    def _take(self, result: dict) -> None:
        if "people" in result:
            self.people = result["people"]
        if "agents" in result:
            self.agents = result["agents"]
        if "pending" in result:
            self.pending = result["pending"]
        if "tables" in result:
            self.tables = result["tables"]
        if "chat" in result:
            self.chat = list(result["chat"])
        if "join" in result:
            self.join = result["join"]
        if "code" in result:
            self.code = result["code"]

    def _read(self) -> None:
        for raw in self._r:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if "event" in msg:
                try:
                    if msg["event"] == "who":
                        self._take(msg)
                        self.on_change()
                    elif msg["event"] == "chat":
                        entry = {k: msg.get(k) for k in ("who", "text", "time", "ai", "friend")}
                        self.chat.append(entry)
                        del self.chat[:-100]
                        self.on_chat(entry)
                    elif msg["event"] == "gift":
                        self.on_gift(str(msg.get("from") or "someone"), float(msg.get("amount") or 0))
                    elif msg["event"] == "settle":
                        self.on_settle(float(msg.get("net") or 0), str(msg.get("note") or ""))
                    elif msg["event"] == "closing":
                        self.on_closing()
                except Exception:           # never let the UI's callback stop us hearing from the House
                    pass
                continue
            with self._lock:
                box = self._pending.pop(msg.get("id"), None)
            if box is not None:
                box["reply"] = msg
                box["event"].set()
        with self._lock:                         # the House went away: fail anything still waiting
            for box in self._pending.values():
                box["reply"] = {"ok": False, "error": "the House closed"}
                box["event"].set()
            self._pending.clear()


class SeatLink:
    '''A seat's stream from the House: frames of 1 byte kind + 4-byte length + payload.'''

    def __init__(self, sock: socket.socket, early: bytes = b""):
        self.sock, self.buf, self.closed = sock, bytearray(early), False

    def send(self, kind: bytes, payload: bytes) -> None:
        self.sock.sendall(kind + struct.pack(">I", len(payload)) + payload)

    def frames(self) -> list:
        '''Whatever whole frames have arrived (call when the socket is readable).'''
        try:
            data = self.sock.recv(1 << 16)
        except OSError:
            data = b""
        if not data:
            self.closed = True
        self.buf += data
        out = []
        while len(self.buf) >= 5:
            n = struct.unpack(">I", self.buf[1:5])[0]
            if len(self.buf) < 5 + n:
                break
            out.append((bytes(self.buf[:1]), bytes(self.buf[5:5 + n])))
            del self.buf[:5 + n]
        return out

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def interrupt_self() -> None:
    '''"Closing" from the House: behave as if Ctrl-C was pressed, so the session saves and leaves.'''
    os.kill(os.getpid(), signal.SIGINT)
