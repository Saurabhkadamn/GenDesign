"""Create the first administrator. The password is asked for here and never stored by this script."""
import asyncio
import getpass

from forma_api import db


async def main():
    email, name = input("Email: ").strip(), input("Name: ").strip()
    password = getpass.getpass("Password (12 characters or more): ")
    if len(password) < 12 or password != getpass.getpass("Password again: "):
        raise SystemExit("The passwords are different or too short. Nothing was created.")
    user = await db.auth("admin/users", method="POST", admin=True, body={"email": email, "password": password, "email_confirm": True})
    user_id = user.get("id") or user["user"]["id"]
    try:
        await db.insert("profiles", {"id": user_id, "email": email, "display_name": name, "role": "admin", "must_change_password": False})
    except Exception:
        await db.auth(f"admin/users/{user_id}", method="DELETE", admin=True)
        raise
    finally:
        await db.close_client()
    print("Administrator created. You can sign in now.")


asyncio.run(main())
