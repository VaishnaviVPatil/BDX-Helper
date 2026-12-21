"""Upload sessions and per-MGA mapping templates.

MVP storage: uploads live in memory and templates in a local JSON file. The
interface is deliberately small so it can move to Postgres (history, templates)
and S3 (raw files) without touching the API layer.
"""

import json
import threading
import uuid
from pathlib import Path
from typing import Dict, Optional

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TEMPLATES_FILE = DATA_DIR / "templates.json"

_lock = threading.Lock()
_uploads: Dict[str, dict] = {}


def new_upload(record: dict) -> str:
    upload_id = uuid.uuid4().hex[:12]
    with _lock:
        _uploads[upload_id] = record
    return upload_id


def get_upload(upload_id: str) -> Optional[dict]:
    return _uploads.get(upload_id)


def _norm_mga(mga: str) -> str:
    return " ".join(mga.lower().split())


def _load_templates() -> dict:
    if TEMPLATES_FILE.exists():
        return json.loads(TEMPLATES_FILE.read_text())
    return {}


def get_template(mga: Optional[str]) -> Optional[Dict[str, str]]:
    if not mga:
        return None
    return _load_templates().get(_norm_mga(mga))


def save_template(mga: str, column_map: Dict[str, str]) -> None:
    """column_map: source column -> standard field, or "" for columns confirmed as unmapped."""
    with _lock:
        templates = _load_templates()
        existing = templates.get(_norm_mga(mga), {})
        existing.update(column_map)
        templates[_norm_mga(mga)] = existing
        DATA_DIR.mkdir(exist_ok=True)
        TEMPLATES_FILE.write_text(json.dumps(templates, indent=2, sort_keys=True))


def list_templates() -> Dict[str, Dict[str, str]]:
    return _load_templates()
