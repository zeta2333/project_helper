# project-helper

项目学习助手：输入 GitHub 仓库地址，自动克隆、分析源码并生成通俗报告；后续可以围绕源码进行流式问答。

## 技术栈

- Backend: FastAPI, LangChain, SQLite, DeepSeek OpenAI-compatible API
- Frontend: Vue 3, Vite, marked, highlight.js
- Runtime: Python 3.11, Node.js 18+

## 快速启动

1. 安装后端依赖

```bat
cd backend
D:\Tools\miniconda3\envs\py311\python.exe -m pip install -r requirements.txt
```

2. 配置后端环境

```bat
copy .env.example .env
```

然后在 `backend\.env` 中填写 `DEEPSEEK_API_KEY`。如果你要用其他 DeepSeek V4 变体，修改 `DEEPSEEK_MODEL`。

3. 启动后端

```bat
cd backend
D:\Tools\miniconda3\envs\py311\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

4. 启动前端

```bat
cd frontend
npm install
npm run dev
```

打开 `http://127.0.0.1:5173`。

## 能力

- GitHub 仓库克隆与重复分析缓存
- 实时 SSE 分析进度
- 技术栈、目录结构、核心文件、模块关系、设计模式和阅读路线报告
- LangChain 源码问答 Agent，提供文件读取、代码搜索、文件列表工具
- 问答流式输出

## 注意

- `data/` 存放克隆仓库和 SQLite 数据库，默认被 `.gitignore` 忽略。
- `backend/.env` 包含密钥，默认被 `.gitignore` 忽略。
- 分析私有仓库前需要确保本机 `git` 已配置访问权限。
