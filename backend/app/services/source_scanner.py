from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from ..config import get_settings

IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".venv",
    "venv",
    "target",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

TEXT_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".vue",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".php",
    ".rb",
    ".swift",
    ".kt",
    ".scala",
    ".html",
    ".css",
    ".scss",
    ".md",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".xml",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".ini",
    ".cfg",
    ".txt",
}

TEXT_FILENAMES = {
    "readme",
    "license",
    "copying",
    "notice",
    "makefile",
    "dockerfile",
}

TECH_HINTS = {
    "FastAPI": ["fastapi", "uvicorn"],
    "Django": ["django"],
    "Flask": ["flask"],
    "Vue": ["vue", "@vitejs/plugin-vue"],
    "React": ["react", "next"],
    "Node.js": ["express", "nestjs", "koa", "vite"],
    "LangChain": ["langchain", "langchain-openai"],
    "SQLAlchemy": ["sqlalchemy", "alembic"],
    "SQLite": ["sqlite3", "better-sqlite3"],
    "PostgreSQL": ["psycopg", "pg"],
    "Tailwind CSS": ["tailwindcss"],
    "Docker": ["dockerfile", "docker-compose"],
}


def scan_repository(repo_path: Path) -> dict:
    settings = get_settings()
    all_files = list(iter_source_files(repo_path))
    selected = [path for path in all_files if path.stat().st_size <= settings.max_file_bytes][: settings.max_analysis_files]
    manifest_files = read_manifests(repo_path)
    file_summaries = [summarize_file(repo_path, path) for path in selected]
    summary = {
        "tree": build_tree(repo_path, max_entries=240),
        "stats": build_stats(repo_path, all_files),
        "tech_stack": detect_tech_stack(repo_path, manifest_files, file_summaries),
        "important_files": pick_important_files(file_summaries),
        "files": file_summaries,
        "manifests": manifest_files,
    }
    return summary


def iter_source_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        parts = set(path.relative_to(root).parts)
        if parts & IGNORE_DIRS:
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS and path.name.lower() not in TEXT_FILENAMES:
            continue
        yield path


def read_text(path: Path, max_chars: int = 16_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:max_chars]
    except OSError:
        return ""


def summarize_file(root: Path, path: Path) -> dict:
    rel = path.relative_to(root).as_posix()
    text = read_text(path, max_chars=10_000)
    imports = extract_imports(text, path.suffix.lower())
    symbols = extract_symbols(text)
    return {
        "path": rel,
        "size": path.stat().st_size,
        "language": language_for(path),
        "imports": imports[:20],
        "symbols": symbols[:30],
        "preview": text[:1800],
    }


def extract_imports(text: str, suffix: str) -> list[str]:
    patterns = [
        r"^\s*import\s+([A-Za-z0-9_./@-]+)",
        r"^\s*from\s+([A-Za-z0-9_./-]+)\s+import",
        r"^\s*const\s+\w+\s*=\s*require\(['\"]([^'\"]+)['\"]\)",
        r"^\s*import\s+.*?\s+from\s+['\"]([^'\"]+)['\"]",
    ]
    imports: list[str] = []
    for pattern in patterns:
        imports.extend(re.findall(pattern, text, flags=re.MULTILINE))
    if suffix in {".json", ".toml", ".yaml", ".yml"}:
        imports.extend(re.findall(r"['\"]([A-Za-z0-9_.@/-]{3,})['\"]\s*:", text)[:30])
    return sorted(set(imports))


def extract_symbols(text: str) -> list[str]:
    patterns = [
        r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)",
        r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)",
        r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)",
        r"^\s*(?:export\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=",
        r"^\s*func\s+([A-Za-z_][A-Za-z0-9_]*)",
    ]
    symbols: list[str] = []
    for pattern in patterns:
        symbols.extend(re.findall(pattern, text, flags=re.MULTILINE))
    return list(dict.fromkeys(symbols))


def language_for(path: Path) -> str:
    mapping = {
        ".py": "Python",
        ".js": "JavaScript",
        ".jsx": "React JSX",
        ".ts": "TypeScript",
        ".tsx": "React TSX",
        ".vue": "Vue",
        ".go": "Go",
        ".rs": "Rust",
        ".java": "Java",
        ".md": "Markdown",
        ".json": "JSON",
        ".yaml": "YAML",
        ".yml": "YAML",
        ".toml": "TOML",
    }
    return mapping.get(path.suffix.lower(), path.suffix.lower().removeprefix(".") or path.name)


def read_manifests(root: Path) -> dict[str, str]:
    names = [
        "README.md",
        "pyproject.toml",
        "requirements.txt",
        "package.json",
        "vite.config.js",
        "vite.config.ts",
        "Dockerfile",
        "docker-compose.yml",
        "Cargo.toml",
        "go.mod",
        "pom.xml",
    ]
    result: dict[str, str] = {}
    for name in names:
        path = root / name
        if path.exists() and path.is_file():
            result[name] = read_text(path, max_chars=12_000)
    return result


def build_tree(root: Path, max_entries: int = 240) -> str:
    lines: list[str] = []
    count = 0
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        rel_parts = path.relative_to(root).parts
        if set(rel_parts) & IGNORE_DIRS:
            continue
        if count >= max_entries:
            lines.append("...")
            break
        depth = len(rel_parts) - 1
        marker = "/" if path.is_dir() else ""
        lines.append(f"{'  ' * depth}- {path.name}{marker}")
        count += 1
    return "\n".join(lines)


def build_stats(root: Path, files: list[Path]) -> dict:
    languages = Counter(language_for(path) for path in files)
    total_bytes = sum(path.stat().st_size for path in files)
    return {
        "file_count": len(files),
        "total_bytes": total_bytes,
        "languages": dict(languages.most_common(12)),
    }


def detect_tech_stack(root: Path, manifests: dict[str, str], file_summaries: list[dict]) -> list[str]:
    haystack = "\n".join(manifests.values()).lower()
    haystack += "\n" + "\n".join(" ".join(item["imports"]) for item in file_summaries).lower()
    detected = []
    for tech, hints in TECH_HINTS.items():
        if any(hint.lower() in haystack for hint in hints):
            detected.append(tech)
    if (root / "package.json").exists():
        detected.append("JavaScript/TypeScript")
    if (root / "requirements.txt").exists() or (root / "pyproject.toml").exists():
        detected.append("Python")
    return sorted(set(detected))


def pick_important_files(file_summaries: list[dict]) -> list[dict]:
    scores: dict[str, int] = defaultdict(int)
    for item in file_summaries:
        path = item["path"].lower()
        if any(name in path for name in ["main.", "app.", "index.", "router", "service", "model", "schema", "config"]):
            scores[item["path"]] += 5
        scores[item["path"]] += min(len(item["symbols"]), 8)
        scores[item["path"]] += min(len(item["imports"]) // 2, 5)
    ranked = sorted(file_summaries, key=lambda item: scores[item["path"]], reverse=True)
    return [
        {
            "path": item["path"],
            "language": item["language"],
            "symbols": item["symbols"][:12],
            "reason": "入口/配置/业务模块可能性高" if scores[item["path"]] >= 5 else "包含可读符号或依赖信息",
        }
        for item in ranked[:18]
    ]


def compact_summary(summary: dict, max_chars: int = 55_000) -> str:
    payload = {
        "tree": summary.get("tree", ""),
        "stats": summary.get("stats", {}),
        "tech_stack": summary.get("tech_stack", []),
        "important_files": summary.get("important_files", []),
        "manifests": summary.get("manifests", {}),
        "files": [
            {
                "path": item["path"],
                "language": item["language"],
                "imports": item["imports"][:12],
                "symbols": item["symbols"][:16],
                "preview": item["preview"][:900],
            }
            for item in summary.get("files", [])[:80]
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return text[:max_chars]
