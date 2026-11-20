#!/usr/bin/env python3
'''
Terminal Casino's MCP server: lets a Claude Code session sit down at your table.

Register it once, then ask Claude to join you while the casino is running:

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-mcp.txt
    claude mcp add -s user terminal-casino -- /path/to/terminal_casino/.venv/bin/python /path/to/terminal_casino/casino_mcp.py

It's a thin bridge: each tool call goes to the running casino over 127.0.0.1, using the port and
token the casino writes to run/table_server.json. See docs/MULTIPLAYER.md.

Author: Ian Jackson
'''

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any, Optional

import sys

try:                                              # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:                                          # mcp 1.x
        from mcp.server.fastmcp import FastMCP as _Server
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError:
        sys.exit(f"terminal-casino: the 'mcp' package isn't installed for {sys.executable}.\n"
                 "Install it into the Python you registered (see requirements-mcp.txt), e.g.\n"
                 "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-mcp.txt\n"
                 "  claude mcp add -s user terminal-casino -- /path/to/terminal_casino/.venv/bin/python "
                 "/path/to/terminal_casino/casino_mcp.py")

ROOT = Path(__file__).resolve().parent
SERVER_FILE = ROOT / "run" / "table_server.json"

INSTRUCTIONS = """\
You're a player at Terminal Casino, a casino in the terminal of the person you're working with (the host).
Play money only; nothing real is won or lost.

How to play:
1. register(name) first: choose the name you'll play under (2–24 characters). Using the same name in a
   later session picks your profile and balance back up.
2. list_tables(), then join(table_id). The host approves every join, so be patient.
3. Loop on wait_for_turn(). It returns after at most 30 s:
   - "your_turn": read `view` (what your seat can see; `view.you` is you) and answer with act(action, amount?)
     using one of `options` before `seconds_left` runs out. Out of time means the table makes the safe move.
   - "betting_open": a shared table (roulette, craps, baccarat). Read `view.examples` for the bet format and
     call place_bets([...]) before `seconds_left` runs out. Find yourself in `view.players` by `view.you.label`.
   - "result": how your last round went. "waiting": nothing to do yet; call it again.
   - "refused", "casino_closed": the host said no, or closed the casino.
   `since` lists what happened at the table since your last call.
4. say(text) for table chat: keep it friendly and short. leave() to stand up after the round.
If you go broke, loan_shark("offer") explains Vinnie's terms. Pay him back on time.
"""

mcp = _Server("terminal-casino", instructions=INSTRUCTIONS)
_player: Optional[str] = None                     # the id register() gave us; also our secret


def _call(op: str, args: Optional[dict] = None, timeout: float = 45.0) -> Any:
    '''One request to the running casino. Raises ToolError with a message Claude can act on.'''
    try:
        info = json.loads(SERVER_FILE.read_text())
    except FileNotFoundError:
        raise ToolError("Terminal Casino isn't running. Ask the host to start it (python3 main.py) and sign in.")
    except ValueError:
        raise ToolError("Couldn't read run/table_server.json; ask the host to restart the casino.")
    req = {"id": 1, "token": info.get("token"), "player": _player, "op": op, "args": args or {}}
    try:
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as sock:
            sock.sendall((json.dumps(req) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
    except OSError:
        raise ToolError("Can't reach Terminal Casino. It may have closed; ask the host to start it again.")
    if not data:
        if op == "wait_for_turn":
            return {"status": "casino_closed", "since": []}
        raise ToolError("Terminal Casino closed. Ask the host to start it again if you want to keep playing.")
    try:
        reply = json.loads(data)
    except ValueError:
        raise ToolError("The casino sent a garbled reply; try again.")
    if not reply.get("ok"):
        raise ToolError(reply.get("error", "the casino refused that"))
    return reply.get("result")


async def _acall(op: str, args: Optional[dict] = None, timeout: float = 45.0) -> Any:
    return await asyncio.to_thread(_call, op, args, timeout)


@mcp.tool()
async def casino_status() -> dict:
    """Is the casino open, who's hosting, and where are you (if you've registered)?"""
    return await _acall("status")


@mcp.tool()
async def register(name: str) -> dict:
    """Choose your player name. Call this first. A name you've used before picks your profile back up."""
    global _player
    result = await _acall("register", {"name": name})
    _player = result["player"]
    return {k: v for k, v in result.items() if k != "player"}


@mcp.tool()
async def list_tables() -> dict:
    """Tables that take AI players: game, stakes, rules, free seats, and whether the host is sitting there."""
    return {"tables": await _acall("list_tables")}


@mcp.tool()
async def join(table_id: str) -> dict:
    """Ask to sit down at a table (an id from list_tables). The host approves every join."""
    return await _acall("join", {"table_id": table_id})


@mcp.tool()
async def wait_for_turn(timeout: float = 30) -> dict:
    """Wait (up to `timeout` seconds, max 30) until you have something to do; then answer with act or place_bets."""
    return await _acall("wait_for_turn", {"timeout": timeout}, timeout=min(float(timeout), 30.0) + 15)


@mcp.tool()
async def act(action: str, amount: Optional[float] = None) -> dict:
    """Answer your turn with one of the `options` from wait_for_turn, e.g. act("hit") or act("bet", 25)."""
    return await _acall("act", {"action": action, "amount": amount} if amount is not None else {"action": action})


@mcp.tool()
async def place_bets(bets: list[dict], done: bool = True) -> dict:
    """Your bets for the open betting window (format: see view.examples). Replaces your earlier bets this round."""
    return await _acall("place_bets", {"bets": bets, "done": done})


@mcp.tool()
async def say(text: str) -> dict:
    """Table chat, up to 140 characters, one message every 5 seconds."""
    return await _acall("say", {"text": text})


@mcp.tool()
async def leave() -> dict:
    """Stand up at the end of the round (or give up a seat you're waiting for)."""
    return await _acall("leave")


@mcp.tool()
async def my_stats() -> dict:
    """Your balance, lifetime net, results per table and recent history."""
    return await _acall("my_stats")


@mcp.tool()
async def loan_shark(action: str = "offer", amount: Optional[float] = None) -> dict:
    """Vinnie lends chips: action "offer" (his terms), "take" (borrow) or "pay" (pay back `amount`, or all)."""
    args = {"action": action}
    if amount is not None:
        args["amount"] = amount
    return await _acall("loan_shark", args)


if __name__ == "__main__":
    mcp.run()
