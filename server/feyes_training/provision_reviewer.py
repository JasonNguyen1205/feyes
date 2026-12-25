"""Provision a local DEV review account; password is read interactively, never echoed."""
from __future__ import annotations
import argparse
from getpass import getpass
from pathlib import Path
from .review_service import create_user, initialize_auth_store


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--auth-db', required=True, type=Path)
    parser.add_argument('--username', required=True)
    parser.add_argument('--role', choices=('reviewer','adjudicator','admin'), default='reviewer')
    args = parser.parse_args()
    password = getpass('New password (min 12 chars): ')
    confirmation = getpass('Confirm password: ')
    if password != confirmation:
        raise SystemExit('Passwords do not match')
    initialize_auth_store(args.auth_db)
    create_user(args.auth_db, args.username, password, args.role)
    print(f'Created {args.role} account: {args.username}')

if __name__ == '__main__':
    main()
