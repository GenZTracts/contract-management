"""Create an already-approved account. This is how the first Superadmin is made
(there is no Superadmin yet to approve anyone) and how development test users
get created. Synthetic data only.

    python -m scripts.create_user --email boss@example.test --name "Synthetic Boss"
    python -m scripts.create_user --email sup@example.test --name "Synthetic Sup" \\
        --role Supervisor --department "Synthetic Cardiology"
    python -m scripts.create_user --email vp@example.test --name "Synthetic VP" \\
        --role "Vice President" \\
        --vp-departments "Synthetic Cardiology,Synthetic Radiology"

--role defaults to Superadmin. A Manager needs --department. A Vice President
needs --vp-departments. The password is typed at a prompt, never passed on the
command line.
"""

import argparse
import getpass
import sys

from app import security
from app.auth import MAX_PASSWORD, MIN_PASSWORD
from db import auth_queries
from db.queries import MANAGER, ROLES, SUPERADMIN, VICE_PRESIDENT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--role", default=SUPERADMIN, choices=ROLES)
    parser.add_argument("--department", help="Department name (required for Manager)")
    parser.add_argument(
        "--vp-departments",
        help="Comma-separated department names (required for Vice President)",
    )
    args = parser.parse_args(argv)

    by_name = {d["name"]: d["department_id"] for d in auth_queries.list_departments()}

    department_id = None
    if args.department:
        if args.department not in by_name:
            print(f"Unknown department: {args.department}", file=sys.stderr)
            return 1
        department_id = by_name[args.department]
    if args.role == MANAGER and department_id is None:
        print("A Manager needs --department.", file=sys.stderr)
        return 1

    vp_ids: tuple[int, ...] = ()
    if args.role == VICE_PRESIDENT:
        names = [n.strip() for n in (args.vp_departments or "").split(",") if n.strip()]
        unknown = [n for n in names if n not in by_name]
        if not names or unknown:
            print(
                "A Vice President needs --vp-departments with known department "
                f"names. Unknown: {', '.join(unknown) or 'none given'}",
                file=sys.stderr,
            )
            return 1
        vp_ids = tuple(sorted({by_name[n] for n in names}))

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

    user_id = auth_queries.create_active_user(
        args.email.strip().lower(),
        args.name.strip(),
        security.hash_password(password),
        args.role,
        department_id,
        vp_ids,
    )
    if user_id is None:
        print("That email is already registered.", file=sys.stderr)
        return 1
    print(f"Created {args.role} account (user_id {user_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
