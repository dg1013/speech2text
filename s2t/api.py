"""The scribe's control API, on 127.0.0.1:8765 only. The Windows hotkey (scripts/win/s2t-toggle.ps1) uses it, and so
can any program on this computer:

    GET  /status          recording or not, the session folder, dictation mode
    POST /start  /stop  /toggle
    POST /mode?dictation=true|false
    GET  /last?n=5        the last n final segments
    WS   /stream          every final segment, command and state change as it happens (JSON)

Requests must name the server as 127.0.0.1:PORT or localhost:PORT, a web page elsewhere is refused (by its Origin,
for the WebSocket too), and a POST needs the header `X-S2T: 1` (s2t/guard.py):

    curl -X POST -H 'X-S2T: 1' http://127.0.0.1:8765/toggle
"""
import asyncio
import contextlib
import socket

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from s2t import guard

PORT = 8765


def build(scribe, port=PORT):
    app = FastAPI(title="s2t scribe", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def checked(request, call_next):
        why = guard.refused(request.headers, port, changes=request.method not in ("GET", "HEAD", "OPTIONS"))
        if why:
            return JSONResponse({"detail": why}, status_code=403)
        return await call_next(request)

    @app.get("/status")
    async def status():
        return scribe.status()

    @app.post("/start")
    async def start():
        await scribe.start()
        return scribe.status()

    @app.post("/stop")
    async def stop():
        scribe.later(scribe.stop("stopped through the API"))  # finishing the last words can take seconds
        return {**scribe.status(), "recording": False}

    @app.post("/toggle")
    async def toggle():
        if scribe.recording:
            return await stop()
        return await start()

    @app.post("/mode")
    async def mode(dictation: bool):
        scribe.dispatch.set_dictation(dictation)
        return scribe.status()

    @app.get("/last")
    async def last(n: int = 1):
        return list(scribe.recent)[-max(n, 1):]

    @app.websocket("/stream")
    async def stream(ws: WebSocket):
        if guard.refused(ws.headers, port):  # before the handshake is accepted: the client gets a 403
            await ws.close(code=1008)
            return
        await ws.accept()
        queue = asyncio.Queue()
        scribe.subscribers.add(queue)
        try:
            while True:
                await ws.send_json(await queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            scribe.subscribers.discard(queue)

    return app


class Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # the scribe answers Ctrl+C itself; uvicorn would take the signals over
        yield


def listen(port):
    """A socket on 127.0.0.1:port, or None if the port is taken (uvicorn would exit the whole program)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        return None
    return sock


async def serve(scribe, sock):
    port = sock.getsockname()[1]
    server = Server(uvicorn.Config(build(scribe, port), log_level="warning", access_log=False, lifespan="off"))
    scribe.api_server = server
    await server.serve(sockets=[sock])
