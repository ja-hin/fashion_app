# ════════════════════════════════════════════════════════════════════
#  AImageGen — CONFIG.
#  Secrets read from ENVIRONMENT VARIABLES first, then fall back to the
#  values below (handy for local dev). On the server, set them via the
#  systemd EnvironmentFile (.env) — see DEPLOY.md — and DO NOT rely on
#  the fallbacks for anything sensitive.
# ════════════════════════════════════════════════════════════════════
import os
from pathlib import Path

# Load a local .env file (KEY=VALUE lines) into the environment if present.
# Real environment variables always win (setdefault), so this is just a
# convenient place to keep secrets on the server without putting them in code.
_envfile = Path(__file__).parent / ".env"
if _envfile.exists():
    for _line in _envfile.read_text().splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

def _env(name, default):
    """Return the env var if set & non-empty, else the fallback."""
    v = os.getenv(name)
    return v if v not in (None, "") else default

# --- Keys -----------------------------------------------------------
# Real key lives in .env (git-ignored) both locally and on the server — never
# hard-code it here, so it's safe to push this file to Git. Empty = DEMO mode.
GEMINI_API_KEY    = _env("GEMINI_API_KEY", "")
STABILITY_API_KEY = _env("STABILITY_API_KEY", "")

# --- Admin account (seeded on first run if no admin exists) ---------
ADMIN_EMAIL    = _env("ADMIN_EMAIL", "admin@vdofy.app")
ADMIN_PASSWORD = _env("ADMIN_PASSWORD", "vdofyadmin")

# Legacy shared password — no longer used (individual accounts replaced it).
TEAM_PASSWORD  = _env("TEAM_PASSWORD", "vdofy2024")

# --- Server ---------------------------------------------------------
PORT       = int(_env("PORT", "8080"))
MAX_IMG_PX = 1400

# --- Starting balance & pricing (admin can change pricing at runtime) --
# Measured in CREDITS. New accounts start with this balance.
DEFAULT_BALANCE_IMAGES = int(_env("DEFAULT_BALANCE_IMAGES", "100"))
PRICE_PER_IMAGE        = 1     # legacy flat fallback; real pricing is the admin grid

# --- What the AI actually costs US (USD per 1,000,000 tokens) --------
# Purely for the "Cost (USD)" column in the Logs tab — this is our own spend
# with Google, NOT what the user is charged (that stays the credits grid above).
# Keep these in sync with Google's published Gemini API price list; a model that
# isn't listed here falls back to TOKEN_RATE_DEFAULT.
# Override on the server without editing code:
#   TOKEN_RATES_USD='{"gemini-3.1-flash-image":{"in":0.30,"out":30.0}}'
import json as _json

TOKEN_RATES_USD = {
    "gemini-3.1-flash-image":      {"in": 0.30, "out": 30.00},
    "gemini-3.1-flash-lite-image": {"in": 0.10, "out": 20.00},
    "gemini-2.5-flash":            {"in": 0.30, "out":  2.50},   # older text-only rows
}
TOKEN_RATE_DEFAULT = {"in": 0.30, "out": 30.00}

try:
    _r = _env("TOKEN_RATES_USD", "")
    if _r:
        TOKEN_RATES_USD.update(_json.loads(_r))
except Exception:
    pass   # bad JSON must never stop the app booting — keep the defaults

# --- Prompt Genie (AI prompt helper) --------------------------------
GENIE_FREE_PER_PROMPT  = 1     # (legacy) free improvements per prompt
GENIE_PRICE_PER_IMPROVE= 0.1   # (legacy) default per-improve charge
GENIE_MAX_PER_PROMPT   = 5     # (legacy) hard cap per prompt