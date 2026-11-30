"""POST speech as JSON to a program on this computer. Only loopback addresses are allowed, so nothing leaves the
computer, and "localhost" is sent to 127.0.0.1: in WSL an IPv6 lookup of localhost goes out to DNS."""
import asyncio
import json
import urllib.parse
import urllib.request

LOOPBACK = ("127.0.0.1", "::1", "localhost")


def local_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK:
        raise ValueError(f"only this computer is allowed (http://127.0.0.1:PORT/...), not {url}")
    if parts.hostname == "localhost":
        parts = parts._replace(netloc=parts.netloc.replace("localhost", "127.0.0.1", 1))
    return urllib.parse.urlunsplit(parts)


async def post(url, payload, timeout=5.0):
    url = local_url(url)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    request = urllib.request.Request(url, json.dumps(payload, ensure_ascii=False).encode(),
                                     {"Content-Type": "application/json"})

    def send():
        with opener.open(request, timeout=timeout) as response:
            return response.status

    return await asyncio.to_thread(send)
