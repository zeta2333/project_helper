<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { marked } from 'marked'
import { markedHighlight } from 'marked-highlight'
import hljs from 'highlight.js'

const API_BASE = import.meta.env.VITE_API_BASE || 'http://127.0.0.1:8000'

const repoUrl = ref('https://github.com/fastapi/fastapi')
const loading = ref(false)
const currentProject = ref(null)
const events = ref([])
const projects = ref([])
const error = ref('')
const question = ref('')
const chat = ref([])
const asking = ref(false)
let eventSource = null
const STREAM_CHUNK_DELAY_MS = 30
const STREAM_CHUNK_SIZE = 2

marked.use(markedHighlight({
  highlight(code, lang) {
    const language = hljs.getLanguage(lang) ? lang : 'plaintext'
    return hljs.highlight(code, { language }).value
  }
}))
marked.setOptions({ gfm: true, breaks: true })

const reportHtml = computed(() => {
  if (!currentProject.value?.report) return ''
  return marked.parse(currentProject.value.report)
})

const progressPercent = computed(() => {
  const last = [...events.value].reverse().find((item) => item.payload?.percent)
  if (currentProject.value?.status === 'completed') return 100
  if (currentProject.value?.status === 'failed') return 100
  return last?.payload?.percent || 0
})

const progressDone = computed(() => currentProject.value?.status === 'completed')

onMounted(async () => {
  await loadProjects()
})

async function loadProjects() {
  const response = await fetch(`${API_BASE}/api/projects`)
  if (response.ok) {
    projects.value = await response.json()
  }
}

async function startAnalysis() {
  error.value = ''
  events.value = []
  chat.value = []
  loading.value = true
  closeEventSource()
  try {
    const response = await fetch(`${API_BASE}/api/projects/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repo_url: repoUrl.value })
    })
    const payload = await response.json()
    if (!response.ok) throw new Error(payload.detail || '分析请求失败')
    await loadProject(payload.project_id)
    if (payload.cached) {
      error.value = ''
      events.value.push({ type: 'completed', message: '命中缓存，已加载上次分析报告', payload: { percent: 100 } })
    } else {
      subscribeProgress(payload.project_id)
    }
    await loadProjects()
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

function subscribeProgress(projectId) {
  let terminalEventReceived = false
  eventSource = new EventSource(`${API_BASE}/api/projects/${projectId}/events`)
  eventSource.addEventListener('progress', (event) => pushProgress('progress', event))
  eventSource.addEventListener('completed', async (event) => {
    terminalEventReceived = true
    pushProgress('completed', event)
    await loadProject(projectId)
    await loadProjects()
    error.value = ''
    closeEventSource()
  })
  eventSource.addEventListener('failed', async (event) => {
    terminalEventReceived = true
    pushProgress('failed', event)
    await loadProject(projectId)
    closeEventSource()
  })
  eventSource.onerror = () => {
    const hasTerminalEvent = terminalEventReceived || events.value.some((item) => item.type === 'completed' || item.type === 'failed')
    if (!hasTerminalEvent && currentProject.value?.status !== 'completed') {
      error.value = '进度连接中断，请刷新项目状态'
    }
    closeEventSource()
  }
}

function pushProgress(type, event) {
  const data = JSON.parse(event.data || '{}')
  events.value.push({ type, message: data.message, payload: data.payload || {} })
}

function closeEventSource() {
  if (eventSource) {
    eventSource.close()
    eventSource = null
  }
}

async function loadProject(projectId) {
  const response = await fetch(`${API_BASE}/api/projects/${projectId}`)
  if (!response.ok) throw new Error('项目加载失败')
  currentProject.value = await response.json()
}

async function selectProject(project) {
  error.value = ''
  events.value = []
  chat.value = []
  closeEventSource()
  repoUrl.value = project.repo_url
  await loadProject(project.id)
}

async function ask() {
  const text = question.value.trim()
  if (!text || !currentProject.value) return
  question.value = ''
  asking.value = true
  chat.value.push({ role: 'user', content: text })
  const assistant = reactive({ role: 'assistant', content: '', tools: [], streaming: true })
  chat.value.push(assistant)
  assistant.tools.push('正在连接源码问答流...')
  await nextTick()
  scrollChat()
  try {
    await consumePollingStream(currentProject.value.id, text, assistant)
  } catch (err) {
    assistant.content += `\n\n请求失败：${err.message}`
  } finally {
    assistant.streaming = false
    asking.value = false
    await nextTick()
    scrollChat()
  }
}

async function consumePollingStream(projectId, text, assistant) {
  const tokenQueue = []
  let streamDone = false
  const pump = window.setInterval(() => {
    const chunk = tokenQueue.shift()
    if (!chunk) return
    assistant.content += chunk
    nextTick().then(scrollChat)
  }, STREAM_CHUNK_DELAY_MS)

  const enqueueToken = (tokenText) => {
    if (!tokenText) return
    const chars = Array.from(tokenText)
    for (let index = 0; index < chars.length; index += STREAM_CHUNK_SIZE) {
      tokenQueue.push(chars.slice(index, index + STREAM_CHUNK_SIZE).join(''))
    }
  }

  try {
    const createResponse = await fetch(`${API_BASE}/api/projects/${projectId}/ask/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: text })
    })
    if (!createResponse.ok) {
      const payload = await createResponse.json()
      throw new Error(payload.detail || '问答任务创建失败')
    }
    const { job_id: jobId } = await createResponse.json()
    assistant.tools.push('后端已连接，正在轮询流式 token...')
    await nextTick()
    scrollChat()

    let cursor = 0
    while (!streamDone) {
      const response = await fetch(`${API_BASE}/api/ask/jobs/${jobId}?cursor=${cursor}`)
      if (!response.ok) throw new Error('问答流读取失败')
      const payload = await response.json()
      cursor = payload.cursor
      for (const item of payload.events) {
        if (item.event === 'tool') assistant.tools.push(item.text)
        if (item.event === 'token') enqueueToken(item.text)
        if (item.event === 'done') streamDone = true
      }
      if (payload.error) throw new Error(payload.error)
      if (payload.done) streamDone = true
      await nextTick()
      scrollChat()
      if (!streamDone) await sleep(300)
    }

    while (tokenQueue.length) {
      await sleep(STREAM_CHUNK_DELAY_MS)
    }
  } finally {
    streamDone = true
    window.clearInterval(pump)
  }
}

async function consumeWebSocketStream(projectId, text, assistant) {
  const tokenQueue = []
  let streamDone = false
  let completed = false

  const enqueueToken = (tokenText) => {
    if (!tokenText) return
    const chars = Array.from(tokenText)
    for (let index = 0; index < chars.length; index += STREAM_CHUNK_SIZE) {
      tokenQueue.push(chars.slice(index, index + STREAM_CHUNK_SIZE).join(''))
    }
  }

  const wsBase = API_BASE.replace(/^http/, 'ws')
  const socket = new WebSocket(`${wsBase}/api/projects/${projectId}/ask/ws?question=${encodeURIComponent(text)}`)
  let finishTimer = null
  const pump = window.setInterval(() => {
    const chunk = tokenQueue.shift()
    if (!chunk) return
    assistant.content += chunk
    nextTick().then(scrollChat)
  }, STREAM_CHUNK_DELAY_MS)

  try {
    await new Promise((resolve, reject) => {
      socket.onopen = async () => {
        assistant.tools.push('后端已连接，等待模型流式 token...')
        await nextTick()
        scrollChat()
      }

      socket.onmessage = async (event) => {
        const data = JSON.parse(event.data || '{}')
        if (data.event === 'tool') assistant.tools.push(data.text)
        if (data.event === 'token') enqueueToken(data.text)
        if (data.event === 'error') {
          completed = true
          streamDone = true
          reject(new Error(data.text || '问答流异常'))
          return
        }
        if (data.event === 'done') {
          completed = true
          streamDone = true
          return
        }
        await nextTick()
        scrollChat()
      }

      socket.onerror = () => {
        reject(new Error('问答流连接中断'))
      }

      socket.onclose = () => {
        streamDone = true
        if (!completed) reject(new Error('问答流连接已关闭'))
      }

      finishTimer = window.setInterval(() => {
        if (streamDone && !tokenQueue.length) {
          window.clearInterval(finishTimer)
          resolve()
        }
      }, 20)
    })
  } finally {
    streamDone = true
    socket.close()
    if (finishTimer) window.clearInterval(finishTimer)
    while (tokenQueue.length) {
      assistant.content += tokenQueue.shift()
      await nextTick()
      scrollChat()
      await sleep(STREAM_CHUNK_DELAY_MS)
    }
    window.clearInterval(pump)
  }
}

async function consumeXhrSseStream(projectId, text, assistant) {
  const tokenQueue = []
  let streamClosed = false
  let connected = false
  let seenLength = 0
  let buffer = ''
  const drainPromise = drainTokenQueue(assistant, tokenQueue, () => streamClosed)

  const enqueueToken = (tokenText) => {
    if (!tokenText) return
    const chars = Array.from(tokenText)
    for (let index = 0; index < chars.length; index += STREAM_CHUNK_SIZE) {
      tokenQueue.push(chars.slice(index, index + STREAM_CHUNK_SIZE).join(''))
    }
  }

  const url = `${API_BASE}/api/projects/${projectId}/ask/stream?question=${encodeURIComponent(text)}`
  const xhr = new XMLHttpRequest()

  try {
    await new Promise((resolve, reject) => {
      const processIncrement = async () => {
        if (!connected && xhr.readyState >= XMLHttpRequest.HEADERS_RECEIVED) {
          connected = true
          assistant.tools.push('后端已连接，等待模型流式 token...')
          await nextTick()
          scrollChat()
        }

        const nextText = xhr.responseText.slice(seenLength)
        seenLength = xhr.responseText.length
        if (!nextText) return

        buffer += nextText.replace(/\r\n/g, '\n')
        const packets = buffer.split('\n\n')
        buffer = packets.pop() || ''
        for (const packet of packets) {
          const event = handleSsePacket(packet, assistant, enqueueToken)
          if (event === 'done') {
            streamClosed = true
            resolve()
            return
          }
        }
        await nextTick()
        scrollChat()
      }

      xhr.open('GET', url, true)
      xhr.onprogress = () => {
        processIncrement().catch(reject)
      }
      xhr.onreadystatechange = () => {
        if (xhr.readyState >= XMLHttpRequest.HEADERS_RECEIVED) {
          processIncrement().catch(reject)
        }
      }
      xhr.onload = () => {
        processIncrement()
          .then(() => {
            streamClosed = true
            resolve()
          })
          .catch(reject)
      }
      xhr.onerror = () => {
        streamClosed = true
        reject(new Error('问答流连接中断'))
      }
      xhr.send()
    })
  } finally {
    streamClosed = true
    xhr.abort()
    await drainPromise
  }
}

async function consumeSseStream(response, assistant) {
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  const tokenQueue = []
  let streamClosed = false

  const enqueueToken = (text) => {
    if (!text) return
    const chars = Array.from(text)
    const chunks = []
    for (let index = 0; index < chars.length; index += STREAM_CHUNK_SIZE) {
      chunks.push(chars.slice(index, index + STREAM_CHUNK_SIZE).join(''))
    }
    tokenQueue.push(...chunks)
  }

  const drainPromise = drainTokenQueue(assistant, tokenQueue, () => streamClosed)

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    const packets = buffer.split('\n\n')
    buffer = packets.pop() || ''
    for (const packet of packets) {
      const event = handleSsePacket(packet, assistant, enqueueToken)
      if (event === 'done') streamClosed = true
      await nextTick()
      scrollChat()
    }
  }
  if (buffer.trim()) {
    const event = handleSsePacket(buffer, assistant, enqueueToken)
    if (event === 'done') streamClosed = true
    await nextTick()
    scrollChat()
  }
  streamClosed = true
  await drainPromise
}

function handleSsePacket(packet, assistant, enqueueToken) {
  const lines = packet.split('\n')
  const event = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
  const raw = lines
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.slice(5).trim())
    .join('\n')
  if (!raw) return
  const data = JSON.parse(raw)
  if (event === 'token') enqueueToken(data.text)
  if (event === 'tool') assistant.tools.push(data.text)
  return event
}

async function drainTokenQueue(assistant, tokenQueue, isStreamClosed) {
  while (!isStreamClosed() || tokenQueue.length) {
    const chunk = tokenQueue.shift()
    if (chunk) {
      assistant.content += chunk
      await nextTick()
      scrollChat()
      await sleep(STREAM_CHUNK_DELAY_MS)
    } else {
      await sleep(16)
    }
  }
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

function renderMarkdown(text) {
  return marked.parse(text || '')
}

function scrollChat() {
  const el = document.querySelector('.chat-log')
  if (el) el.scrollTop = el.scrollHeight
}
</script>

<template>
  <main class="shell">
    <section class="grid">
      <aside class="side-panel">
        <div class="brand-card">
          <h1>project-helper</h1>
          <span>源码学习助手</span>
      </div>

      <form class="repo-form" @submit.prevent="startAnalysis">
        <label for="repo">GitHub 仓库地址</label>
        <div class="input-row">
          <input id="repo" v-model="repoUrl" type="url" placeholder="https://github.com/owner/repo" />
          <button type="submit" :disabled="loading">
            <span v-if="loading">提交中</span>
            <span v-else>开始分析</span>
          </button>
        </div>
      </form>
        <p v-if="error" class="error-box">{{ error }}</p>
        <div class="panel-head">
          <h2>项目缓存</h2>
          <button class="ghost" type="button" @click="loadProjects">刷新</button>
        </div>
        <div class="project-list">
          <button
            v-for="project in projects"
            :key="project.id"
            class="project-item"
            :class="{ active: currentProject?.id === project.id }"
            type="button"
            @click="selectProject(project)"
          >
            <span>{{ project.repo_key }}</span>
            <small>{{ project.status }}</small>
          </button>
          <p v-if="!projects.length" class="empty">暂无缓存项目。</p>
        </div>
      </aside>

      <section class="workspace">
        <div class="status-card">
          <div>
            <span class="label">分析进度</span>
            <h2>{{ currentProject?.repo_key || '等待仓库输入' }}</h2>
          </div>
          <div class="ring" :class="{ done: progressDone }" :style="{ '--progress': `${progressPercent * 3.6}deg` }">
            <span>{{ progressDone ? '✔' : `${progressPercent}%` }}</span>
          </div>
        </div>

        <div class="timeline">
          <div v-for="(item, index) in events" :key="`${item.type}-${index}`" class="timeline-row" :class="item.type">
            <span class="node"></span>
            <p>{{ item.message }}</p>
          </div>
        </div>

        <article v-if="currentProject?.report" class="report markdown-body" v-html="reportHtml"></article>
        <article v-else class="report placeholder">
          <h2>报告区域</h2>
        </article>
      </section>

      <section class="chat-panel">
        <div class="panel-head">
          <h2>源码问答</h2>
          <span class="label">LangChain Agent</span>
        </div>
        <div class="chat-log">
          <div v-for="(message, index) in chat" :key="index" class="message" :class="message.role">
            <strong>{{ message.role === 'user' ? '你' : 'Agent' }}</strong>
            <div v-if="message.tools?.length" class="tool-list">
              <span v-for="(tool, toolIndex) in message.tools" :key="toolIndex">{{ tool }}</span>
            </div>
            <div v-if="message.streaming" class="markdown-body streaming-text">
              {{ message.content }}<span class="stream-cursor"></span>
            </div>
            <div v-else class="markdown-body" v-html="renderMarkdown(message.content)"></div>
          </div>
        </div>
        <form class="ask-form" @submit.prevent="ask">
          <textarea v-model="question" :disabled="!currentProject?.report || asking" placeholder="针对源码提问，Agent 会搜索和读取真实文件后回答"></textarea>
          <button type="submit" :disabled="!currentProject?.report || asking || !question.trim()">
            {{ asking ? '回答中' : '发送' }}
          </button>
        </form>
      </section>
    </section>
  </main>
</template>
