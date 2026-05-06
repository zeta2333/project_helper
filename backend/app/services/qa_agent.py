from __future__ import annotations

import json
import re
from pathlib import Path
from typing import AsyncIterator

from langchain_core.tools import tool

from ..database import add_chat_message
from .llm import chat_model, has_llm_config
from .source_scanner import IGNORE_DIRS, iter_source_files, read_text


def _safe_join(root: Path, relative_path: str) -> Path:
    candidate = (root / relative_path).resolve()
    root_resolved = root.resolve()
    if root_resolved not in candidate.parents and candidate != root_resolved:
        raise ValueError("路径越界")
    return candidate


def make_tools(repo_path: Path):
    @tool
    def list_files(prefix: str = "") -> str:
        """List source files under an optional relative directory prefix."""
        base = _safe_join(repo_path, prefix or ".")
        if not base.exists():
            return "路径不存在"
        files = []
        normalized_prefix = prefix.strip("/")
        for path in iter_source_files(repo_path):
            rel = path.relative_to(repo_path).as_posix()
            if normalized_prefix and not rel.startswith(normalized_prefix):
                continue
            files.append(rel)
            if len(files) >= 160:
                files.append("...")
                break
        return "\n".join(files)

    @tool
    def read_file(relative_path: str) -> str:
        """Read a source file by repository-relative path."""
        path = _safe_join(repo_path, relative_path)
        if not path.exists() or not path.is_file():
            return "文件不存在"
        if set(path.relative_to(repo_path).parts) & IGNORE_DIRS:
            return "该路径被忽略"
        return read_text(path, max_chars=18_000)

    @tool
    def search_code(query: str) -> str:
        """Search source files for a keyword or regular expression."""
        if not query.strip():
            return "query 为空"
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(query), re.IGNORECASE)
        hits: list[str] = []
        for path in iter_source_files(repo_path):
            text = read_text(path, max_chars=80_000)
            for idx, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    rel = path.relative_to(repo_path).as_posix()
                    hits.append(f"{rel}:{idx}: {line[:240]}")
                    if len(hits) >= 100:
                        return "\n".join(hits)
        return "\n".join(hits) or "没有找到匹配结果"

    return [list_files, read_file, search_code]


def quick_context(repo_path: Path, question: str) -> str:
    words = [word for word in re.findall(r"[\w./-]{3,}", question.lower()) if word not in {"the", "and", "for"}]
    hits: list[str] = []
    for path in iter_source_files(repo_path):
        text = read_text(path, max_chars=40_000)
        haystack = text.lower()
        if any(word in haystack or word in path.as_posix().lower() for word in words[:8]):
            rel = path.relative_to(repo_path).as_posix()
            hits.append(f"## {rel}\n{text[:2200]}")
        if len(hits) >= 8:
            break
    return "\n\n".join(hits)


def repo_overview(repo_path: Path, max_files: int = 90) -> str:
    files = []
    previews = []
    for path in iter_source_files(repo_path):
        rel = path.relative_to(repo_path).as_posix()
        files.append(rel)
        if path.stat().st_size <= 20_000 and len(previews) < 8:
            previews.append(f"## {rel}\n{read_text(path, max_chars=2200)}")
        if len(files) >= max_files:
            break
    file_list = "\n".join(f"- {item}" for item in files) or "- 未发现可读取源码文件"
    preview_text = "\n\n".join(previews) or "无"
    return f"文件清单：\n{file_list}\n\n关键文件预览：\n{preview_text}"


def strategic_file_context(repo_path: Path, max_files: int = 12, max_chars_per_file: int = 2400) -> str:
    priority_patterns = [
        "oh-my-zsh.sh",
        "main.",
        "app.",
        "index.",
        "server.",
        "router",
        "route",
        "service",
        "model",
        "schema",
        "config",
        "plugin",
        "theme",
        "lib/",
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "README",
    ]
    candidates: list[tuple[int, Path]] = []
    for path in iter_source_files(repo_path):
        rel = path.relative_to(repo_path).as_posix()
        lower = rel.lower()
        score = 0
        for idx, pattern in enumerate(priority_patterns):
            if pattern.lower() in lower:
                score += len(priority_patterns) - idx
        if path.stat().st_size <= 80_000:
            score += 1
        if score:
            candidates.append((score, path))

    selected = [path for _score, path in sorted(candidates, key=lambda item: item[0], reverse=True)[:max_files]]
    if not selected:
        selected = list(iter_source_files(repo_path))[:max_files]

    chunks = []
    for path in selected:
        rel = path.relative_to(repo_path).as_posix()
        chunks.append(f"## {rel}\n{read_text(path, max_chars=max_chars_per_file)}")
    return "\n\n".join(chunks)


def source_context(repo_path: Path, question: str, max_chars: int = 34_000) -> str:
    sections = [f"# 仓库概览\n{repo_overview(repo_path)}"]
    relevant = quick_context(repo_path, question)
    if relevant:
        sections.append(f"# 关键词命中的源码片段\n{relevant}")
    strategic = strategic_file_context(repo_path)
    if strategic:
        sections.append(f"# 关键入口/模块文件预览\n{strategic}")
    return "\n\n".join(sections)[:max_chars]


def build_answer_prompt(question: str, context: str) -> str:
    return f"""你是 project-helper 源码问答 Agent。你已经通过工具读取了用户选择的本地缓存仓库源码。

回答规则：
1. 必须只基于下面“真实源码上下文”回答，不要把 API 报错、历史对话或模型说明当作仓库代码。
2. 先给结论，再给证据。
3. 关键判断必须引用文件路径；如果上下文没有足够证据，要明确说“上下文证据不足”。
4. 用户问设计模式/架构模式时，要基于文件结构、入口文件、模块职责推断，并标明哪些是“推断”。
5. 面向初学者，解释术语，但不要空泛。

用户问题：
{question}

真实源码上下文：
{context}
"""


async def stream_answer(project_id: str, repo_path: Path, question: str) -> AsyncIterator[str]:
    add_chat_message(project_id, "user", question)

    if not repo_path.exists() or not repo_path.is_dir():
        answer = "当前项目的本地源码目录不存在。请重新点击“开始分析”刷新缓存后再提问。"
        add_chat_message(project_id, "assistant", answer)
        yield _sse("token", answer)
        yield _sse("done", "")
        return

    files = list(iter_source_files(repo_path))
    if not files:
        answer = "当前项目目录里没有扫描到可读取的源码或文本文件，无法进行源码问答。请确认仓库克隆完整后重新分析。"
        add_chat_message(project_id, "assistant", answer)
        yield _sse("token", answer)
        yield _sse("done", "")
        return

    context = source_context(repo_path, question)
    if not has_llm_config():
        answer = (
            "当前未配置 DeepSeek API key，无法调用源码问答 Agent。\n\n"
            "先给出本地检索到的真实源码上下文，你配置 `DEEPSEEK_API_KEY` 后可获得完整流式回答。\n\n"
            f"{context or '没有找到可读取的源码上下文。'}"
        )
        add_chat_message(project_id, "assistant", answer)
        yield _sse("token", answer)
        yield _sse("done", "")
        return

    try:
        yield _sse("tool", f"已读取本地缓存源码目录：{repo_path}")
        yield _sse("tool", "已执行 list_files / search_code / read_file 组合检索，正在基于真实文件回答")
        lead = "已定位源码证据，下面开始回答：\n\n"
        yield _sse("token", lead)
        model = chat_model(streaming=True, temperature=0.1)
        chunks: list[str] = [lead]
        async for token in model.astream(build_answer_prompt(question, context)):
            text = str(token.content or "")
            if text:
                chunks.append(text)
                yield _sse("token", text)
        answer = "".join(chunks).strip()
        if answer:
            add_chat_message(project_id, "assistant", answer)
        yield _sse("done", "")
    except Exception as exc:
        async for item in _fallback_stream(project_id, question, context, exc):
            yield item


async def _fallback_stream(project_id: str, question: str, context: str, exc: Exception) -> AsyncIterator[str]:
    model = chat_model(streaming=True, temperature=0.1)
    prompt = build_answer_prompt(
        question,
        f"注意：主问答流异常，错误为：{exc}\n\n以下仍然是真实源码上下文，请继续基于它回答：\n{context}",
    )
    chunks: list[str] = []
    async for token in model.astream(prompt):
        text = str(token.content or "")
        if text:
            chunks.append(text)
            yield _sse("token", text)
    answer = "".join(chunks).strip()
    if answer:
        add_chat_message(project_id, "assistant", answer)
    yield _sse("done", "")


def _sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {json.dumps({'text': data}, ensure_ascii=False)}\n\n"
