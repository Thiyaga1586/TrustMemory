"""Update one DuckDNS name from the EC2 host without exposing its token in argv.

DuckDNS detects the source public IPv4 when ``ip`` is omitted. Run this on the
instance, never on the operator's laptop. A successful HTTPS request alone is not
enough: DuckDNS can return HTTP 200 with a ``KO`` body.
"""
from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from validate_env import validate


def update(values: dict[str, str], *, wait: bool = True) -> None:
    domain = values["DOMAIN"]
    subdomain = values.get("DUCKDNS_SUBDOMAIN", "")
    token = values.get("DUCKDNS_TOKEN", "")
    if domain != f"{subdomain}.duckdns.org" or not token:
        raise ValueError("DuckDNS hostname and private updater settings must match")

    # URL is constructed inside this process and never printed or passed to curl.
    query = urlencode({"domains": subdomain, "token": token, "ip": "", "verbose": "true"})
    with urlopen("https://www.duckdns.org/update?" + query, timeout=15) as response:
        lines = response.read(256).decode("ascii").strip().splitlines()
    if len(lines) < 2 or lines[0] != "OK":
        raise ValueError("DuckDNS rejected the update")
    public_ip = lines[1].strip()
    try:
        socket.inet_aton(public_ip)
    except OSError as exc:
        raise ValueError("DuckDNS did not return a public IPv4") from exc
    if not wait:
        print("DuckDNS update accepted (IP withheld).")
        return

    # Wait for the name to resolve before starting Caddy's public TLS challenge.
    deadline = time.monotonic() + 120
    while True:
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(domain, 443, socket.AF_INET)}
        except OSError:
            addresses = set()
        if public_ip in addresses:
            print("DuckDNS update accepted and hostname resolves to this server (IP withheld).")
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("DuckDNS update accepted but DNS has not propagated")
        time.sleep(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("env_file", type=Path)
    parser.add_argument("--no-wait", action="store_true", help="For periodic refresh after initial deployment")
    args = parser.parse_args()
    try:
        update(validate(args.env_file), wait=not args.no_wait)
    except (ValueError, OSError, TimeoutError):
        print("ERROR: DuckDNS update or DNS check failed; inspect hostname/token/network privately.", file=sys.stderr)
        raise SystemExit(1)
