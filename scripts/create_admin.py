"""Create the first User admin account (there is no User admin yet to approve anyone).

    python -m scripts.create_admin --email admin@example.test --name "Synthetic User Admin"

The password is typed at a prompt, never passed on the command line.
"""

import argparse
import getpass
import sys

from app import security
from app.auth import MAX_PASSWORD, MIN_PASSWORD
from db import auth_queries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args(argv)

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        print(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters.",
            file=sys.stderr,
        )
        return 1

    user_id = auth_queries.create_admin(
        args.email.strip().lower(), args.name.strip(), security.hash_password(password)
    )
    if user_id is None:
        print("That email is already registered.", file=sys.stderr)
        return 1
    print(f"Created User admin account (user_id {user_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
