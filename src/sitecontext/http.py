"""Small, polite HTTP client (stdlib only).

Every request identifies the tool (Nominatim and Overpass require it) and only ever carries the site
address or coordinates - never project, client or owner names.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from . import __version__

USER_AGENT = f"sitecontext/{__version__} (+https://github.com/sumanthreddyc/sitecontext)"

_last: dict[str, float] = {}


def get(
    url: str, data: bytes | None = None, timeout: float = 120, retries: int = 2, min_interval: float = 0.0
) -> bytes:
    """GET (or POST when ``data`` is given) ``url``; retries on 429 / 5xx / network errors.

    ``min_interval`` spaces consecutive calls to the same host (Nominatim allows 1 request per second).
    """
    host = url.split("/")[2]
    wait = _last.get(host, 0.0) + min_interval - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            _last[host] = time.monotonic()
            return body
        except urllib.error.HTTPError as ex:
            if ex.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries:
                raise
        time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("unreachable")
