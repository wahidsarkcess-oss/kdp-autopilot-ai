"""Find a free port for the app, so it still starts when another program already uses 8501.

Prints the port number alone on standard output (for start.bat, start-home-wifi.bat and run.sh)
and explains any change on standard error. Exits with code 1 when no port in the range is free.
Usage:  python scripts/free_port.py [--host localhost|0.0.0.0] [--first 8501] [--last 8510]
It only looks at this computer (127.0.0.1 and its own addresses); it sends nothing anywhere.
"""

from __future__ import annotations

import argparse
import socket
import sys

DEFAULT_FIRST = 8501
DEFAULT_LAST = 8510


def port_is_free(port: int, host: str = "localhost") -> bool:
    """True when nothing answers on the port here and this program may listen on it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return False  # another program (often an older copy of the app) is already listening
    bind_host = "127.0.0.1" if host in ("localhost", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        try:
            server.bind((bind_host, port))
        except OSError:
            return False
    return True


def find_free_port(first: int = DEFAULT_FIRST, last: int = DEFAULT_LAST, host: str = "localhost") -> int | None:
    for port in range(first, last + 1):
        if port_is_free(port, host):
            return port
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a free port for KDP AUTOPILOT AI.")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--first", type=int, default=DEFAULT_FIRST)
    parser.add_argument("--last", type=int, default=DEFAULT_LAST)
    args = parser.parse_args(argv)
    port = find_free_port(args.first, args.last, args.host)
    if port is None:
        print(f"Ports {args.first} to {args.last} are all in use. Close other app windows (black windows) "
              "or restart the computer, then try again.", file=sys.stderr)
        return 1
    if port != args.first:
        print(f"Port {args.first} is already in use (perhaps the app is already open in another window), "
              f"so the app will use port {port}.", file=sys.stderr)
    print(port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
