import os
from pathlib import Path


ALLOWED_ENV = {
    "JD_COOKIE", "JD_CART_URL", "OPENAI_API_KEY", "OPENAI_MODEL",
    "DATABASE_PATH", "HOST", "PORT",
}


def load_dotenv(path):
    """Tiny dependency-free .env loader; existing environment variables win."""
    path = Path(path)
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in ALLOWED_ENV or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ[key] = value
