"""POST speech as JSON to a program on this computer. Only loopback addresses are allowed, so nothing leaves the
computer, and "localhost" is sent to 127.0.0.1: in WSL an IPv6 lookup of localhost goes out to DNS.

local_opener() is how every request of the scribe's to a program on this computer is sent (the detector, the
tracker, vimBot's model, the live server, the notes page): never through a proxy, and following a redirect only to
the same address (scheme, host and port), so a server can't send a request, and the credentials it carries (the
detector's key), anywhere else."""
import asyncio
import json
import urllib.error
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


class RefusedRedirect(urllib.error.URLError):
    """A redirect elsewhere than the address asked, which isn't followed."""


def origin(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or {"http": 80, "https": 443}.get(parts.scheme)


class SameOrigin(urllib.request.HTTPRedirectHandler):
    """Redirects are followed only to the scheme, host and port the request went to."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if origin(target) != origin(req.full_url):
            fp.close()
            raise RefusedRedirect(f"{req.full_url.split('?')[0]} answered {code} with a redirect to "
                                  f"{target.split('?')[0]}, which isn't followed: only the address asked is")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def local_opener():
    """An opener for programs on this computer: no proxy, and redirects to the same address only."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), SameOrigin())


async def post(url, payload, timeout=5.0):
    url = local_url(url)
    opener = local_opener()  # never through a proxy, nor redirected elsewhere
    request = urllib.request.Request(url, json.dumps(payload, ensure_ascii=False).encode(),
                                     {"Content-Type": "application/json"})

    def send():
        with opener.open(request, timeout=timeout) as response:
            return response.status

    return await asyncio.to_thread(send)
