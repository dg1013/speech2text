"""Who may use a server the scribe runs on 127.0.0.1: the control API (s2t/api.py) and the notes page
(s2t/notes_app.py).

Listening on 127.0.0.1 keeps other computers out, but not a web page open in a browser on this one. Three checks
keep those out, and let local programs (the Windows hotkey, a script, the scribe itself) in:

- Host: a request must name the server as 127.0.0.1:PORT or localhost:PORT. A page elsewhere can only reach the
  server under another name (DNS rebinding: a name of its own that leads here), and is refused.
- Origin: a browser says which page a request comes from. One from any page but the server's own is refused; a
  program that isn't a browser sends no Origin, and is let in. WebSocket handshakes are checked the same way, since
  browsers let any page open a WebSocket to any address.
- The X-S2T header: a request that changes something (a POST) needs `X-S2T: 1`. A page elsewhere can't send a header
  of its own to this server without asking first (a CORS preflight), which these servers never allow.
"""
HEADER = "X-S2T"


def hosts(port):
    """The names the server answers to."""
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


def origins(port):
    """The pages allowed to talk to it: its own."""
    return {f"http://{host}" for host in hosts(port)}


def refused(headers, port, changes=False):
    """Why a request with these headers (any mapping with .get, keys in lower case) is refused, or None when it is let
    in. changes: the request changes something, and so needs the X-S2T header."""
    if (headers.get("host") or "").lower() not in hosts(port):
        return "this server answers requests addressed to 127.0.0.1 or localhost only"
    origin = headers.get("origin")
    if origin is not None and origin.lower() not in origins(port):
        return "this server answers its own pages and programs on this computer only, not other web pages"
    if changes and headers.get(HEADER.lower()) != "1":
        return f"a request that changes something needs the header {HEADER}: 1"
    return None
