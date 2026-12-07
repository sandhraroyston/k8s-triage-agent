"""Settings read from the environment (.env locally, a Kubernetes Secret later).

Keeping every URL and limit here means the same code runs on your laptop
and inside the cluster; only the environment changes.
"""
import os

from dotenv import load_dotenv

load_dotenv()

PROM_URL = os.getenv("PROM_URL", "http://localhost:9090").rstrip("/")
DATABASE_URL = os.getenv("DATABASE_URL", "")
ALLOWED_NAMESPACES = {
    ns.strip() for ns in os.getenv("ALLOWED_NAMESPACES", "scenarios").split(",") if ns.strip()
}
MAX_TOOL_OUTPUT = int(os.getenv("MAX_TOOL_OUTPUT", "4000"))
LOG_TAIL_LINES = int(os.getenv("LOG_TAIL_LINES", "200"))