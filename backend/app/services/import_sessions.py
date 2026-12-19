"""Short-lived server-side import sessions.

The browser uploads a file once. The server keeps the bytes on disk and hands
back an opaque token; preview and commit then refer to the token, so a 5,000-row
statement is parsed and written by the server instead of being round-tripped
through JSON in the browser. Sessions are single-use, household-scoped, and
expire after an hour.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

SESSION_TTL_SECONDS = 3600
# The client-sent path allowed 20,000 rows. Server-side parsing is cheaper, but
# an import is still bounded: a statement larger than this is more likely a
# mis-selected file than a month of transactions.
HARD_ROW_LIMIT = 5000
CHUNK_ROWS = 1000

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class ImportSessionError(Exception):
    """Session missing, expired, or owned by another household."""


@dataclass
class ImportSession:
    token: str
    household_id: str
    file_name: str
    path: Path
    delimiter: str
    headers: list[str]
    total_rows: int
    truncated: bool
    created_at: float


def _root() -> Path:
    root = Path(settings.import_dir) if settings.import_dir else Path(
        tempfile.gettempdir(), "pecunia-imports"
    )
    root.mkdir(parents=True, exist_ok=True)
    return root


def _meta_path(token: str) -> Path:
    return _root() / f"{token}.json"


def _data_path(token: str) -> Path:
    return _root() / f"{token}.csv"


def create_session(
    *,
    household_id,
    file_name: str,
    content: bytes,
    delimiter: str,
    headers: list[str],
    total_rows: int,
) -> ImportSession:
    token = secrets.token_urlsafe(24)
    path = _data_path(token)
    path.write_bytes(content)
    session = ImportSession(
        token=token,
        household_id=str(household_id),
        file_name=file_name,
        path=path,
        delimiter=delimiter,
        headers=headers,
        total_rows=total_rows,
        truncated=total_rows > HARD_ROW_LIMIT,
        created_at=time.time(),
    )
    _meta_path(token).write_text(
        json.dumps(
            {
                "household_id": session.household_id,
                "file_name": file_name,
                "delimiter": delimiter,
                "headers": headers,
                "total_rows": total_rows,
                "created_at": session.created_at,
            }
        )
    )
    return session


def load_session(token: str, household_id) -> ImportSession:
    if not _TOKEN_RE.match(token or ""):
        raise ImportSessionError("Import session not found")
    meta_file = _meta_path(token)
    data_file = _data_path(token)
    try:
        meta = json.loads(meta_file.read_text())
    except (OSError, ValueError):
        raise ImportSessionError("Import session expired — upload the file again") from None
    if meta.get("household_id") != str(household_id):
        # Same answer as a missing token: never confirm another household's id.
        raise ImportSessionError("Import session not found")
    if time.time() - float(meta.get("created_at", 0)) > SESSION_TTL_SECONDS or not data_file.exists():
        discard_session(token)
        raise ImportSessionError("Import session expired — upload the file again")
    return ImportSession(
        token=token,
        household_id=meta["household_id"],
        file_name=meta.get("file_name", ""),
        path=data_file,
        delimiter=meta.get("delimiter", ","),
        headers=list(meta.get("headers") or []),
        total_rows=int(meta.get("total_rows", 0)),
        truncated=int(meta.get("total_rows", 0)) > HARD_ROW_LIMIT,
        created_at=float(meta.get("created_at", 0)),
    )


def discard_session(token: str) -> None:
    for path in (_meta_path(token), _data_path(token)):
        with contextlib.suppress(OSError):
            path.unlink()


def sweep_expired() -> int:
    """Delete sessions past their TTL; called opportunistically on upload."""
    removed = 0
    now = time.time()
    for meta_file in _root().glob("*.json"):
        token = meta_file.stem
        try:
            meta = json.loads(meta_file.read_text())
            expired = now - float(meta.get("created_at", 0)) > SESSION_TTL_SECONDS
        except (OSError, ValueError):
            expired = True
        if expired:
            discard_session(token)
            removed += 1
    return removed


def read_rows(session: ImportSession, chunk_rows: int = CHUNK_ROWS):
    """Yield the stored CSV's rows in bounded chunks.

    Each chunk is a list of dicts keyed by header, matching what the browser
    used to POST. Memory stays at one chunk regardless of file size.
    """
    import csv
    import io

    from app.imports.csv_import import _decode

    text = _decode(session.path.read_bytes())
    reader = csv.DictReader(io.StringIO(text), delimiter=session.delimiter)
    chunk: list[dict[str, str]] = []
    for row in reader:
        chunk.append({(k or "").strip(): (v or "") for k, v in row.items()})
        if len(chunk) >= chunk_rows:
            yield chunk
            chunk = []
    if chunk:
        yield chunk
