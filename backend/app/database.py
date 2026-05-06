from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_settings

_lock = threading.RLock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_path() -> Path:
    return get_settings().data_dir / "project_helper.sqlite3"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                repo_url TEXT NOT NULL,
                repo_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                repo_path TEXT,
                report TEXT,
                summary_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            )
            """
        )
        conn.commit()


def row_to_project(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["summary"] = json.loads(data.pop("summary_json") or "{}")
    return data


def upsert_project(project: dict[str, Any]) -> None:
    payload = project.copy()
    payload["summary_json"] = json.dumps(payload.pop("summary", {}) or {}, ensure_ascii=False)
    now = utc_now()
    payload.setdefault("created_at", now)
    payload["updated_at"] = now
    with _lock, connect() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                id, repo_url, repo_key, status, repo_path, report, summary_json, error, created_at, updated_at
            )
            VALUES (
                :id, :repo_url, :repo_key, :status, :repo_path, :report, :summary_json, :error, :created_at, :updated_at
            )
            ON CONFLICT(id) DO UPDATE SET
                repo_url=excluded.repo_url,
                repo_key=excluded.repo_key,
                status=excluded.status,
                repo_path=excluded.repo_path,
                report=excluded.report,
                summary_json=excluded.summary_json,
                error=excluded.error,
                updated_at=excluded.updated_at
            """,
            payload,
        )
        conn.commit()


def find_project_by_key(repo_key: str) -> dict[str, Any] | None:
    with _lock, connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE repo_key = ?", (repo_key,)).fetchone()
    return row_to_project(row)


def get_project(project_id: str) -> dict[str, Any] | None:
    with _lock, connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row_to_project(row)


def list_projects() -> list[dict[str, Any]]:
    with _lock, connect() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC LIMIT 50").fetchall()
    return [row_to_project(row) for row in rows if row is not None]


def update_project(project_id: str, **fields: Any) -> None:
    if not fields:
        return
    if "summary" in fields:
        fields["summary_json"] = json.dumps(fields.pop("summary") or {}, ensure_ascii=False)
    fields["updated_at"] = utc_now()
    assignments = ", ".join(f"{key}=:{key}" for key in fields)
    fields["id"] = project_id
    with _lock, connect() as conn:
        conn.execute(f"UPDATE projects SET {assignments} WHERE id=:id", fields)
        conn.commit()


def add_chat_message(project_id: str, role: str, content: str) -> None:
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO chat_messages(project_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (project_id, role, content, utc_now()),
        )
        conn.commit()


def get_recent_messages(project_id: str, limit: int = 8) -> list[dict[str, str]]:
    with _lock, connect() as conn:
        rows = conn.execute(
            """
            SELECT role, content FROM chat_messages
            WHERE project_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (project_id, limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]
