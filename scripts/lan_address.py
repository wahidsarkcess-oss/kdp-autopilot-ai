"""Print this computer's addresses on the local network, for opening the app from a phone.

Reads the computer's own network settings only; it sends nothing anywhere.
Usage:  python scripts/lan_address.py [port]
"""

import socket
import sys


def lan_addresses() -> list[str]:
    try:
        _, _, addresses = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        return []
    private = ("10.", "192.168.") + tuple(f"172.{n}." for n in range(16, 32))
    return sorted({a for a in addresses if a.startswith(private)})


if __name__ == "__main__":
    port = sys.argv[1] if len(sys.argv) > 1 else "8501"
    found = lan_addresses()
    if not found:
        print("Could not find this computer's home network address. Run 'ipconfig' and use the IPv4 Address.")
    for address in found:
        print(f"On your iPhone (same Wi-Fi), open:  http://{address}:{port}")
