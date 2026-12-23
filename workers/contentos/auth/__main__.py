"""CLI for bootstrapping first-user setup codes and invites: `python -m contentos.auth`."""

from __future__ import annotations

import argparse
import sys

from contentos import db
from contentos.auth.passkeys import AuthError, PasskeyService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m contentos.auth")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_boot = sub.add_parser("bootstrap", help="Generate a one-time code for the first user")
    p_boot.add_argument("--name", required=True, help="Display name (e.g. Gautam)")
    p_boot.add_argument("--handle", default=None, help="Optional handle")

    p_inv = sub.add_parser("invite", help="Generate a one-time code for the second person (max 2)")
    p_inv.add_argument("--name", required=True, help="Display name")
    p_inv.add_argument("--handle", default=None, help="Optional handle")

    p_dev = sub.add_parser("add-device", help="Generate a one-time code to add a device to an existing user")
    p_dev.add_argument("--handle", required=True, help="Existing user handle")

    args = parser.parse_args(argv)
    service = PasskeyService()
    try:
        if args.cmd == "bootstrap":
            out = service.create_setup_code(
                purpose="first_user", display_name=args.name, handle=args.handle
            )
        elif args.cmd == "invite":
            out = service.create_setup_code(
                purpose="second_user", display_name=args.name, handle=args.handle
            )
        else:
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT id FROM auth_users WHERE handle = %s", (args.handle,)
                ).fetchone()
                if row is None:
                    raise AuthError(f"User handle not found: {args.handle}")
                uid = str(row["id"])
            out = service.create_setup_code(purpose="add_device", user_id=uid)
    except AuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"One-time code ({out['purpose']}): {out['code']}")
    print(f"Expires at: {out['expires_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
