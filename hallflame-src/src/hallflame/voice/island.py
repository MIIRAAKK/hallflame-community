"""Push only phase and mute state to the local Island WebView. No capture, text or remote RPC."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from pathlib import Path

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

log=logging.getLogger(__name__)
PORT=47653
ORIGINS=("http://tauri.localhost","https://tauri.localhost","tauri://localhost")
PHASES=("connecting","listening","thinking","speaking","executing","muted","offline")
KEY=Path(__file__).resolve().parents[4]/".beta"/"island-link.bin"


def proof(key: bytes, role: str, challenge: str) -> str:
    return hmac.new(key,(role+":"+challenge).encode("ascii"),hashlib.sha256).hexdigest()


class IslandLink:
    def __init__(self, mute, stop, connected=lambda x:None, key=None):
        self._key=key
        self._mute,self._stop,self._connected=mute,stop,connected
        self._clients={}
        self._last=("connecting",True)
        self._server=None

    async def start(self, port=PORT):
        try:
            if self._key is None:
                self._key=KEY.read_bytes()
            if len(self._key)!=32:
                raise ValueError("Invalid Island pairing")
            self._server=await serve(self._handle,"127.0.0.1",port,origins=ORIGINS,
                                     max_size=256,max_queue=4,compression=None,open_timeout=3,
                                     close_timeout=1,ping_interval=20,ping_timeout=8)
        except (ValueError,OSError) as exc:
            log.warning("Island unavailable: %s. Voice continues.",type(exc).__name__)
            return False
        return True

    async def close(self):
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server=None

    def publish(self,phase: str,muted: bool):
        state=(phase if phase in PHASES else "offline",bool(muted))
        if self._last!=state:
            self._last=state
            for event in self._clients.values():
                event.set()

    async def _send(self,ws,event):
        while True:
            await event.wait()
            event.clear()
            state,muted=self._last
            await ws.send(json.dumps(dict(phase=state,muted=muted)))

    async def _handle(self,ws):
        if ws.request.path!="/voice" or len(self._clients)>=2:
            await ws.close(1008)
            return
        nonce=secrets.token_hex(24)
        try:
            async with asyncio.timeout(3):
                await ws.send(json.dumps({"challenge":nonce,"proof":proof(self._key,"island-server",nonce)}))
                msg=await ws.recv()
                if not isinstance(msg,str) or not msg.isascii() or not hmac.compare_digest(
                        msg,proof(self._key,"island-ui",nonce)):
                    await ws.close(1008)
                    return
            event=self._clients[ws]=asyncio.Event()
            event.set()
            self._connected(True)
            log.info("Island UI connected")
            sender=asyncio.create_task(self._send(ws,event))
            try:
                async for msg in ws:
                    if msg=="stop":
                        self._stop()
                    elif msg in ("mute","unmute"):
                        self._mute(msg=="mute")
                    else:
                        await ws.close(1008)
                        break
            finally:
                self._clients.pop(ws,None)
                sender.cancel()
                await asyncio.gather(sender,return_exceptions=True)
                if not self._clients:
                    self._connected(False)
        except (ConnectionClosed,TimeoutError):
            pass
