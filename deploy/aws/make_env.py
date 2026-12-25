"""Write the settings of a server whose database is Supabase online. setup.sh passes the answers in the environment."""
import base64
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit


def problem(answers):
    if not re.fullmatch(r"https://[a-z0-9.-]+", answers["URL"]):
        return "The project address must look like https://abc.supabase.co"
    if not answers["PUBLIC_KEY"] or not answers["SECRET_KEY"]:
        return "Both keys are needed."
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*\.[a-z]{2,}", answers["SITE"]):
        return "The address of the site must be a name such as cad.example.com, without https://"
    database = urlsplit(answers["DATABASE"].replace("[YOUR-PASSWORD]", "x"))
    if database.scheme not in ("postgres", "postgresql") or not database.hostname or not database.username:
        return "The database address must start with postgresql://"
    if not (database.hostname.endswith(".pooler.supabase.com") and database.port == 5432):
        return "Choose the address of the session pooler. It ends with .pooler.supabase.com:5432/postgres"
    return None


def settings(answers, memory_gb):
    at = urlsplit(answers["DATABASE"].replace("[YOUR-PASSWORD]", "x"))
    database = f"postgresql://{at.username}:{quote(answers['PASSWORD'], safe='')}@{at.hostname}:{at.port}{at.path or '/postgres'}"
    return {
        "SUPABASE_URL": answers["URL"], "SUPABASE_PUBLISHABLE_KEY": answers["PUBLIC_KEY"], "SUPABASE_SECRET_KEY": answers["SECRET_KEY"],
        "SUPABASE_DATABASE_URL": database, "FORMA_DATABASE_TLS": "require",
        "SUPABASE_ON_THIS_SERVER": "false", "SUPABASE_NETWORK": "forma_outside",
        "COMPOSE_PROFILES": "https", "SITE_ADDRESS": answers["SITE"],
        "FORMA_ENVIRONMENT": "aws", "FORMA_ALLOWED_ORIGINS": f"https://{answers['SITE']}", "FORMA_SECURE_COOKIES": "true",
        "MODEL_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
        "FORMA_PUBLIC_SITE": "true", "FORMA_LEGAL_NAME": "", "FORMA_LEGAL_PLACE": "", "FORMA_SUPPORT_EMAIL": "",
        # The website and the API need about 2 GB. The rest is for geometry and simulation.
        "CAD_MEMORY": f"{max(2, memory_gb - 2)}g", "FORMA_CAD_SECONDS": "600",
        "SWITCH_OFF_MINUTES": "30",
    }


def main():
    answers = {name: os.environ.get(name, "").strip() for name in ("URL", "PUBLIC_KEY", "SECRET_KEY", "DATABASE", "PASSWORD", "SITE")}
    answers["URL"] = answers["URL"].rstrip("/")
    if wrong := problem(answers):
        sys.exit(wrong + " Nothing was saved. Start again.")
    memory = round(int(re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 1024 ** 2)
    file = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(file, "w") as out:
        out.write("# Keep this file private, and keep a copy of MODEL_ENCRYPTION_KEY: without it saved AI keys cannot be read.\n")
        for name, value in settings(answers, memory).items():
            out.write(f"{name}={value}\n")


if __name__ == "__main__":
    main()
