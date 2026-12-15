"""Set or reset the owner password from the computer that runs the app.

Usage:  python -m kdp_autopilot.owner_cli

The password is typed without being shown and is stored only as a salted
hash. Every signed-in session ends.
"""

from __future__ import annotations

import getpass
import sys

from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.db.session import session_scope


def main(argv: list[str] | None = None) -> int:
    ctx = bootstrap()
    first = getpass.getpass("New owner password: ")
    second = getpass.getpass("Type it again: ")
    if first != second:
        print("The two passwords are different. Nothing changed.", file=sys.stderr)
        return 1
    try:
        with session_scope(ctx.session_factory) as session:
            owner_auth.set_password_locally(session, first)
    except owner_auth.AuthError as exc:
        print(f"{exc} Nothing changed.", file=sys.stderr)
        return 1
    print("Owner password set. Sign in on the Publishing Manager page.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
