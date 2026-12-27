import os
import secrets

JWT_SECRET_FROM_ENV = "JWT_SECRET" in os.environ
JWT_SECRET = os.environ.get("JWT_SECRET") or secrets.token_urlsafe(32)
TOKEN_HOURS = int(os.environ.get("TOKEN_HOURS", "8"))

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "12345")
ADMIN_RESET = os.environ.get("ADMIN_RESET", "0") == "1"
