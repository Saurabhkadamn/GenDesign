"""Environment configuration. Never serialize this module's settings to clients."""
import os
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_key: str
    publishable_key: str
    encryption_key: str
    environment: str
    executor: str
    origins: tuple[str, ...]
    secure_cookies: bool
    free_only: bool
    nemotron_testing: bool
    resource_budgets_enabled: bool
    runtime_version: str
    work_dir: str = ""
    public_storage_url: str = ""
    private_model_hosts: tuple[str, ...] = ()

    @property
    def storage_url(self) -> str:
        return self.public_storage_url or self.supabase_url

    @property
    def configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key and self.publishable_key)


def private_runtime() -> str:
    """The private CAD worker writes the identity of its installed engine here."""
    folder = os.getenv("FORMA_WORK_DIR") if os.getenv("FORMA_EXECUTOR") == "local" else None
    path = Path(folder) / "runtime-version" if folder else None
    return path.read_text(encoding="utf-8").strip() if path and path.is_file() else ""


@lru_cache
def settings() -> Settings:
    hosted = os.getenv("VERCEL") == "1"
    return Settings(
        supabase_url=os.getenv("SUPABASE_URL", os.getenv("NEXT_PUBLIC_SUPABASE_URL", "")).rstrip("/"),
        supabase_key=os.getenv("SUPABASE_SECRET_KEY", ""),
        publishable_key=os.getenv("SUPABASE_PUBLISHABLE_KEY", os.getenv("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "")),
        encryption_key=os.getenv("MODEL_ENCRYPTION_KEY", ""),
        environment=os.getenv("FORMA_ENVIRONMENT", os.getenv("VERCEL_ENV", "development")),
        executor=os.getenv("FORMA_EXECUTOR", "vercel"),
        origins=tuple(x.strip().rstrip("/") for x in os.getenv("FORMA_ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if x.strip()),
        secure_cookies=hosted or os.getenv("FORMA_SECURE_COOKIES") == "true",
        free_only=os.getenv("OPENROUTER_FREE_ONLY", "false") == "true",
        nemotron_testing=os.getenv("OPENROUTER_NEMOTRON_TESTING") == "true",
        # Test deployments may opt out of Forma's internal monthly reservation
        # ledger. Provider and platform quotas still apply; correctness and
        # cleanup guards remain active.
        resource_budgets_enabled=os.getenv("FORMA_RESOURCE_BUDGETS", "true").lower() == "true",
        runtime_version=os.getenv("CAD_RUNTIME_VERSION") or private_runtime() or "forma-python-v2",
        # Shared folder used by the private CAD worker (FORMA_EXECUTOR=local).
        work_dir=os.getenv("FORMA_WORK_DIR", ""),
        # Address browsers use for files, when it differs from the server's own address.
        public_storage_url=os.getenv("SUPABASE_PUBLIC_URL", "").rstrip("/"),
        # Hosts on the company network that may serve models over plain HTTP.
        private_model_hosts=tuple(x.strip().lower() for x in os.getenv("FORMA_PRIVATE_MODEL_HOSTS", "").split(",") if x.strip()),
    )
