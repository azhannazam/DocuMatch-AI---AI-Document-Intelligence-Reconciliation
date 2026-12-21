"""Create the first administrator from the command line, instead of the setup page.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\create_admin.py
"""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from pydantic import ValidationError

from app.config import Settings
from app.container import Container, build_container
from app.errors import ApiError
from app.schemas.user import AdminSetup


def _create(container: Container) -> int:
    if not container.users.needs_setup():
        print("An account already exists. Use the Users page to add more.")
        return 1
    username = input("Username: ")
    display_name = input("Display name: ")
    password = getpass.getpass("Password (at least 10 characters): ")
    if getpass.getpass("Repeat the password: ") != password:
        print("The passwords do not match.")
        return 1
    try:
        request = AdminSetup(username=username, display_name=display_name, password=password)
        user = container.users.create_admin_from_command_line(request)
    except ValidationError as error:
        for issue in error.errors():
            print(f"{issue['loc'][0]}: {issue['msg'].removeprefix('Value error, ')}")
        return 1
    except ApiError as error:
        print(error.message)
        return 1
    print(f"Administrator '{user.username}' created.")
    return 0


def main() -> int:
    container = build_container(Settings())
    try:
        return _create(container)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        return 1
    finally:
        container.close()


if __name__ == "__main__":
    raise SystemExit(main())
