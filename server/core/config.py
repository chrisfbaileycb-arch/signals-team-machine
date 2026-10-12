"""Configuration module for the Browser-Deployable CrewAI Platform.

Handles environment variables, security defaults, directory paths,
and Render deployment configuration.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
SKILLS_DIR = DATA_DIR / "skills"
PREVIEWS_DIR = DATA_DIR / "previews"
SCHEDULES_FILE = DATA_DIR / "schedules.json"

# Ensure data directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
SKILLS_DIR.mkdir(parents=True, exist_ok=True)
PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)

# Master Password Authentication
APP_PASSWORD = os.getenv("APP_PASSWORD", "crewai-secret-key-change-me")
TOKEN_SECRET = os.getenv("TOKEN_SECRET", secrets.token_hex(32))
TOKEN_EXPIRY_HOURS = int(os.getenv("TOKEN_EXPIRY_HOURS", "72"))

# Server Settings
PORT = int(os.getenv("PORT", "8000"))
HOST = os.getenv("HOST", "0.0.0.0")

# Telemetry
os.environ["CREWAI_TELEMETRY_OPT_OUT"] = "true"
