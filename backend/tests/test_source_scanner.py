from __future__ import annotations

from pathlib import Path

from app.services.source_scanner import scan_repository


def test_scan_repository_detects_python_fastapi(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "from fastapi import FastAPI\n\napp = FastAPI()\n\n@app.get('/')\ndef root():\n    return {'ok': True}\n",
        encoding="utf-8",
    )

    summary = scan_repository(tmp_path)

    assert "FastAPI" in summary["tech_stack"]
    assert summary["stats"]["file_count"] == 2
    assert any(item["path"] == "main.py" for item in summary["important_files"])
