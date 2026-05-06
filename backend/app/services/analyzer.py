from __future__ import annotations

import asyncio
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from .llm import chat_model, has_llm_config
from .source_scanner import compact_summary, scan_repository

REPORT_SYSTEM = """你是 project-helper，一个给初学者讲源码的高级全栈工程师。
你的目标是把仓库讲到“没有背景的人也能看懂”，但不能胡编。
必须使用中文，结构清晰，解释关键概念时给类比。
如果信息来自推断，要标注“推断”。
"""


def heuristic_report(repo_url: str, summary: dict) -> str:
    stats = summary.get("stats", {})
    tech_stack = "、".join(summary.get("tech_stack", [])) or "未明显识别"
    important = "\n".join(f"- `{item['path']}`：{item.get('reason', '')}" for item in summary.get("important_files", [])[:12])
    return f"""# 项目分析报告

> 当前未配置 DeepSeek API key，以下是基于静态扫描生成的本地报告。

## 1. 项目概述

仓库：{repo_url}

这个项目包含约 {stats.get('file_count', 0)} 个可分析文本文件，主要技术栈为：{tech_stack}。

## 2. 技术栈

{tech_stack}

## 3. 目录结构

```text
{summary.get('tree', '')}
```

## 4. 核心文件

{important or "- 暂未识别出明显核心文件。"}

## 5. 阅读建议

1. 先读 README、配置文件和入口文件，弄清楚项目启动方式。
2. 再读路由、服务、模型或组件文件，建立“入口 -> 业务处理 -> 数据读写”的链路。
3. 最后读测试、脚本和部署文件，理解工程化细节。

## 6. 后续提问建议

- “这个项目的启动入口在哪里？”
- “用户请求从进入系统到返回结果经过哪些模块？”
- “哪些文件最值得先读？”
"""


async def analyze_source(repo_url: str, repo_path: Path) -> tuple[dict, str]:
    summary = scan_repository(repo_path)
    if not has_llm_config():
        return summary, heuristic_report(repo_url, summary)

    model = chat_model(streaming=False, temperature=0.15)
    prompt = f"""请基于下面的仓库静态扫描信息，生成完整源码学习报告。

仓库地址：{repo_url}

报告必须包含这些章节：
1. 项目一句话解释
2. 这个项目解决什么问题
3. 技术栈和每个技术的作用
4. 目录结构导读
5. 核心模块逐个解释
6. 关键数据流/请求流
7. 可能使用的设计模式或工程模式
8. 新手阅读路线，按 30 分钟、2 小时、1 天三个阶段给建议
9. 可以继续追问的问题

输出 Markdown。代码路径使用反引号。语言要通俗，但技术判断要严谨。

仓库扫描信息：
```json
{compact_summary(summary)}
```
"""
    try:
        response = await asyncio.wait_for(
            model.ainvoke([SystemMessage(content=REPORT_SYSTEM), HumanMessage(content=prompt)]),
            timeout=90,
        )
        return summary, str(response.content)
    except Exception as exc:  # noqa: BLE001 - keep analysis usable when the LLM is unavailable
        report = heuristic_report(repo_url, summary)
        report += f"\n\n> DeepSeek 报告生成未完成，已自动降级为本地静态报告。错误：`{exc}`\n"
        return summary, report
