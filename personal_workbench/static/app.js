const app = document.querySelector('#app');
const dialog = document.querySelector('#dialog');
const notifications = document.querySelector('#notifications');

const icons = {
  brand: '<path d="M5 5.5 12 2l7 3.5v13L12 22l-7-3.5v-13Z"/><path d="m5 5.5 7 4 7-4m-7 4v12m-7-9.5 7 4 7-4"/>',
  home: '<path d="m3 10 9-7 9 7v10h-6v-6H9v6H3V10Z"/>',
  archive: '<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v12h14V8m-9 4h4"/>',
  knowledge: '<path d="M4 19V5a2 2 0 0 1 2-2h14v17H6a2 2 0 0 1 0-4h14M8 7h8m-8 4h6"/>',
  skill: '<path d="M9 3a2 2 0 0 0-2 2v2H4v4h2a2 2 0 0 1 0 4H4v5h5v-2a2 2 0 0 1 4 0v2h6v-5h-2a2 2 0 0 1 0-4h2V7h-4V5a2 2 0 0 0-2-2H9Z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="m9 3-1 3-3 1 1 3-2 2 2 2-1 3 3 1 1 3h6l1-3 3-1-1-3 2-2-2-2 1-3-3-1-1-3H9Z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  file: '<path d="M6 3h8l4 4v14H6V3Z"/><path d="M14 3v5h4M9 12h6m-6 4h6"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  shield: '<path d="m12 3 8 3v5a10 10 0 0 1-8 10 10 10 0 0 1-8-10V6l8-3Z"/><path d="m9 12 2 2 4-4"/>',
  paperclip: '<path d="m8 13 6-6a2 2 0 0 1 3 3l-7 7a4 4 0 0 1-6-6l8-8a6 6 0 0 1 8 8l-8 8"/>',
  chat: '<path d="M21 11.5A8.5 8.5 0 0 1 12.5 20H4l1.2-4.6A8.5 8.5 0 1 1 21 11.5Z"/><path d="M9 12h7"/>',
  spark: '<path d="M12 2 14 9l7 3-7 2-2 8-3-8-7-2 7-3 3-7Z"/>',
  user: '<circle cx="12" cy="8" r="3"/><path d="M5 20a7 7 0 0 1 14 0"/>',
  send: '<path d="m3 4 18 8-18 8 4-8-4-8Zm4 8h14"/>',
  edit: '<path d="m14 6 4 4m-7 7-6 2 2-6L17 3l4 4-10 10Z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  upload: '<path d="M12 15V4m-4 4 4-4 4 4M4 15v5h16v-5"/>',
  download: '<path d="M12 4v11m-4-4 4 4 4-4M4 16v4h16v-4"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8v.2"/>',
  check: '<path d="m5 12 4 4 10-10"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5m-18 4 9 5 9-5"/>',
};

const sections = {
  home: ['工作台', 'home'],
  archive: ['工作归档', 'archive'],
  knowledge: ['知识与记忆', 'knowledge'],
  skills: ['技能库', 'skill'],
  settings: ['设置', 'settings'],
};

const memoryStatuses = { pending: '待审核', approved: '已启用', dismissed: '已停用' };
const memoryKinds = { workflow: '业务流程', preference: '工作偏好' };
const jobLabels = { draft: '生成文档', chat: '对话', memory: '提炼记忆' };
const eventLabels = {
  task_created: '创建任务', task_updated: '更新任务', document_added: '上传资料', document_failed: '解析失败',
  draft_saved: '保存版本', task_archived: '完成归档', chat: '对话', draft: '生成文档', memory: '提炼记忆',
  run_queued: '运行排队', run_succeeded: '运行完成', run_failed: '运行失败', memory_updated: '审核记忆',
};

const prompts = [
  ['梳理业务流程', '业务流程', '从业务资料中梳理流程、责任人、输入输出和目前待确认的问题。', 'layers'],
  ['整理会议纪要', '会议纪要', '整理背景、讨论结论、决策及待办。缺失的信息标为待确认。', 'chat'],
  ['起草工作汇报', '工作汇报', '根据这次工作材料起草汇报，包含当前进展、风险和下一步安排。', 'file'],
];

const state = {
  route: { page: 'home' }, status: null, tasks: [], searchTasks: [], task: null, memories: [], skills: [],
  sidebarQuery: '', archiveQuery: '', taskCategory: '', memoryQuery: '', memoryStatus: '', editDraft: false,
  mobileOpen: false, error: '', busy: new Set(), taskRequest: 0, viewRequest: 0,
};

const taskLocals = new Map();
let polling;
let searchDelay;

function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.file}</svg>`;
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
}

function badge(label, tone = '') {
  return `<span class="badge ${tone}">${esc(label)}</span>`;
}

function downloadStatus(status) {
  if (status?.model_ready || !status?.model_download) return '';
  const percent = status.model_download.percent;
  return Number.isFinite(percent) ? `模型下载中 · ${Math.floor(percent)}%` : '模型下载中';
}

function itemButton(action, label, options = {}) {
  const { id, data = '', iconName, variant = '', hideLabel = false, disabled = false } = options;
  return `<button type="button" class="button ${variant}" data-action="${action}" ${id === undefined ? '' : `data-id="${Number(id)}"`} ${data} ${hideLabel ? `aria-label="${esc(label)}" title="${esc(label)}"` : ''} ${disabled ? 'disabled' : ''}>${iconName ? icon(iconName) : ''}${hideLabel ? '' : esc(label)}</button>`;
}

function linkButton(href, label, iconName, variant = 'small') {
  return `<a class="button ${variant}" href="${esc(href)}">${iconName ? icon(iconName) : ''}${esc(label)}</a>`;
}

function time(value) {
  const date = new Date(value);
  if (!value || Number.isNaN(+date)) return '';
  const sameDay = date.toDateString() === new Date().toDateString();
  const formatted = new Intl.DateTimeFormat('zh-CN', sameDay
    ? { hour: '2-digit', minute: '2-digit', hour12: false }
    : { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
  return `<time datetime="${esc(value)}">${sameDay ? '今天 ' : ''}${esc(formatted)}</time>`;
}

function setContent(node, html) {
  if (!node || node.innerHTML === html) return;
  const active = document.activeElement;
  const activeId = node.contains(active) ? active.id : '';
  const selection = activeId && typeof active.selectionStart === 'number'
    ? [active.selectionStart, active.selectionEnd] : null;
  node.innerHTML = html;
  if (activeId) {
    const next = document.getElementById(activeId);
    next?.focus({ preventScroll: true });
    if (selection) next?.setSelectionRange(...selection);
  }
}

async function api(path, options = {}) {
  const { body, ...request } = options;
  if (body !== undefined) {
    request.body = body instanceof FormData ? body : JSON.stringify(body);
    if (!(body instanceof FormData)) request.headers = { 'Content-Type': 'application/json' };
  }
  let response;
  try {
    response = await fetch(path, request);
  } catch {
    throw new Error('无法连接工作台服务，请确认服务仍在运行。');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map(entry => entry.msg).filter(Boolean).join('；') : '';
    throw new Error(message || `操作未完成（${response.status}）`);
  }
  return data;
}

function notify(message, tone = '') {
  const alert = document.createElement('div');
  alert.className = tone;
  alert.textContent = message;
  notifications.append(alert);
  window.setTimeout(() => alert.remove(), 5200);
}

function taskLocalKey(id) {
  return `workbench-task-${JSON.stringify([state.status?.data_dir ?? null, id])}`;
}

function findTaskLocal(id) {
  const key = taskLocalKey(id);
  if (taskLocals.has(key)) return taskLocals.get(key);
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(key));
  } catch { /* In-memory editing remains available. */ }
  const local = saved && typeof saved === 'object'
    ? saved : { message: '', mode: 'draft', editor: null, memoryIds: [], skillIds: [] };
  taskLocals.set(key, local);
  return local;
}

function storeLocal(id) {
  try {
    sessionStorage.setItem(taskLocalKey(id), JSON.stringify(findTaskLocal(id)));
  } catch { /* Browser storage limit leaves the current session live. */ }
}

function readRoute() {
  const hash = window.location.hash.slice(1);
  const task = /^task-(\d+)$/.exec(hash);
  return task ? { page: 'task', id: Number(task[1]) } : { page: Object.hasOwn(sections, hash) ? hash : 'home' };
}

function navigate(page, id) {
  state.mobileOpen = false;
  const next = page === 'task' ? `task-${id}` : page;
  if (window.location.hash === `#${next}`) {
    drawShell();
  } else {
    window.location.hash = next;
  }
}

function initializeShell() {
  app.innerHTML = `
    <aside class="sidebar" id="sidebar" aria-label="侧边栏">
      <div class="brand">
        <div class="brand-icon">${icon('brand')}</div>
        <div><strong>工作记</strong><span>个人知识中台</span></div>
        ${itemButton('toggle-menu', '关闭菜单', { iconName: 'close', variant: 'mobile-menu icon-only', hideLabel: true })}
      </div>
      ${itemButton('new-task', '新建任务', { iconName: 'plus', variant: 'sidebar-new' })}
      <a class="button sidebar-new" href="/desk">任务调度台</a>
      <nav class="sidebar-nav" id="nav" aria-label="主导航"></nav>
      <div class="sidebar-tasks">
        <div class="sidebar-heading">任务列表</div>
        <label class="search-box">${icon('search')}<input type="search" id="task-search" aria-label="搜索任务" placeholder="搜索任务" autocomplete="off"></label>
        <select id="task-category-filter" aria-label="按任务分类筛选"></select>
        <div class="task-items" id="task-items"></div>
      </div>
      <div class="sidebar-footer">${icon('shield')}<span>本机工作空间</span></div>
    </aside>
    <div class="page">
      <header class="topbar">
        <div class="action-row topbar-actions">
          ${itemButton('toggle-menu', '打开菜单', { iconName: 'menu', variant: 'mobile-menu icon-only', hideLabel: true, data: 'aria-controls="sidebar" aria-expanded="false" id="menu-open"' })}
          <div class="breadcrumb" id="breadcrumb" aria-label="当前位置"></div>
        </div>
        <button type="button" class="model-status" data-action="navigate" data-page="settings" id="model-status"></button>
      </header>
      <main id="content" tabindex="-1" class="page-content"></main>
    </div>`;
  app.removeAttribute('aria-busy');
}

function drawSidebar() {
  const activePage = state.route.page === 'task' ? 'home' : state.route.page;
  const pendingCount = state.memories.filter(item => item.status === 'pending').length;
  setContent(document.querySelector('#nav'), Object.entries(sections).map(([key, [title, glyph]]) =>
    `<button type="button" class="nav-button" data-action="navigate" data-page="${key}" ${activePage === key ? 'aria-current="page"' : ''}>
        ${icon(glyph)}<span>${title}</span>${key === 'knowledge' && pendingCount ? `<span class="nav-count">${pendingCount}</span>` : ''}
      </button>`).join(''));
  const query = state.sidebarQuery.trim();
  const categories = [...new Set(state.tasks.map(task => task.business_type).filter(Boolean))].sort();
  setContent(document.querySelector('#task-category-filter'), '<option value="">全部分类</option>' + categories.map(category =>
    `<option value="${esc(category)}" ${state.taskCategory === category ? 'selected' : ''}>${esc(category)}</option>`).join(''));
  const tasks = (query ? state.searchTasks : state.tasks.filter(task => task.status === 'active'))
    .filter(task => !state.taskCategory || task.business_type === state.taskCategory).slice(0, 16);
  setContent(document.querySelector('#task-items'), tasks.length ? tasks.map(task =>
    `<button type="button" class="task-item" data-action="open-task" data-id="${task.id}" ${state.route.id === task.id ? 'aria-current="true"' : ''}>
      ${icon(task.status === 'archived' ? 'archive' : 'file')}
      <span><strong title="${esc(task.title)}">${esc(task.title)}</strong><small>${time(task.updated_at)}</small></span>
    </button>`).join('') : `<div class="sidebar-empty">${query ? '没有匹配任务' : '暂无进行中的任务'}</div>`);
}

function drawShell() {
  drawSidebar();
  document.querySelector('#sidebar').classList.toggle('open', state.mobileOpen);
  document.querySelector('#menu-open').setAttribute('aria-expanded', String(state.mobileOpen));
  const currentSection = state.route.page === 'task' ? 'home' : state.route.page;
  const currentTitle = state.route.page === 'task' ? state.task?.title || '任务详情' : sections[currentSection][0];
  setContent(document.querySelector('#breadcrumb'), `<span>${currentSection === 'home' && state.route.page === 'task' ? '工作台' : '工作记'}</span>${icon('chevron')}<span class="current">${esc(currentTitle)}</span>`);
  setContent(document.querySelector('#model-status'), `<span class="dot ${state.status?.model_ready ? 'online' : ''}"></span><span>${
    state.status ? (state.status.model_ready ? '本机模型已连接' : downloadStatus(state.status) || '本机模型尚未连接') : '服务状态待确认'
  }</span>`);
  drawContent();
}

function heading(title, subtitle = '', actions = '') {
  return `<header class="page-heading"><div><h1>${esc(title)}</h1>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>${actions ? `<div class="action-row">${actions}</div>` : ''}</header>`;
}

function card(title, glyph, body, actions = '', extra = '') {
  return `<section class="card ${extra}"><div class="card-heading"><h2>${icon(glyph)}${esc(title)}</h2>${actions}</div>${body}</section>`;
}

function notice(text, tone = '') {
  return `<div class="notice ${tone}">${icon(tone === 'good' ? 'check' : 'info')}<div>${esc(text)}</div></div>`;
}

function empty(text) {
  return `<p class="empty-panel">${esc(text)}</p>`;
}

function renderHome() {
  const recent = state.tasks.slice(0, 6);
  const rows = recent.map(task => `<button type="button" class="recent-row" data-action="open-task" data-id="${task.id}">
    ${icon(task.status === 'archived' ? 'archive' : 'file')}<span><strong>${esc(task.title)}</strong><span class="muted small-text">${time(task.updated_at)}</span></span>
    ${badge(task.status === 'archived' ? '已归档' : '进行中', task.status === 'active' ? 'good' : '')}
  </button>`).join('');
  const starters = prompts.map(([title, , , glyph], index) => itemButton('new-task', title, { id: index, iconName: glyph, variant: 'quick-item' })).join('');
  return `<section class="card home-hero">
    <div class="hero-art" aria-hidden="true"></div>
    <div class="hero-content">
      <h1>从一项工作开始</h1>
      <p>上传资料、在对话中整理文档。每次完成后保留过程，还可以把做法存成下次能用的记忆。</p>
      ${itemButton('new-task', '新建任务', {iconName: 'plus'})}
    </div>
  </section>
  <div class="home-lower">
    ${card('最近任务', 'clock', recent.length ? `<div class="card-body">${rows}</div>` : empty('创建任务后，可以在这里继续工作。'))}
    ${card('常用工作', 'layers', `<div class="card-body tight-stack">${starters}</div>`)}
  </div>`;
}

function showInline(content, sources = [], messageId = '') {
  return esc(content).replace(/\[S(\d+)\]/g, (original, index) => {
    const source = sources[Number(index) - 1];
    return source
      ? `<button type="button" class="inline-source" data-action="message-source" data-id="${Number(messageId)}" data-index="${Number(index) - 1}" aria-label="查看来源 S${Number(index)}">[S${Number(index)}]</button>`
      : original;
  });
}

function rich(content, sources, messageId) {
  const lines = String(content ?? '').split(/\r?\n/);
  const output = [];
  let listTag = '';
  let code = null;
  function closeList() {
    if (listTag) output.push(`</${listTag}>`);
    listTag = '';
  }
  for (const line of lines) {
    if (/^\s*\x60{3}/.test(line)) {
      if (code !== null) {
        output.push(`<pre>${esc(code.join('\n'))}</pre>`);
        code = null;
      } else {
        closeList();
        code = [];
      }
      continue;
    }
    if (code !== null) {
      code.push(line);
      continue;
    }
    const item = /^(?:\s*)([-*+]|\d+\.)\s+(.*)$/.exec(line);
    if (item) {
      const tag = item[1].endsWith('.') ? 'ol' : 'ul';
      if (listTag !== tag) {
        closeList();
        listTag = tag;
        output.push(`<${tag}>`);
      }
      output.push(`<li>${showInline(item[2], sources, messageId)}</li>`);
      continue;
    }
    closeList();
    const header = /^(#{1,6})\s+(.*)$/.exec(line);
    if (header) {
      const level = Math.min(4, header[1].length + 1);
      output.push(`<h${level}>${showInline(header[2], sources, messageId)}</h${level}>`);
    } else if (line.trim()) {
      output.push(`<p>${showInline(line, sources, messageId)}</p>`);
    }
  }
  closeList();
  if (code !== null) output.push(`<pre>${esc(code.join('\n'))}</pre>`);
  return `<div class="rich-text">${output.join('')}</div>`;
}

function renderMessage(message) {
  const isUser = message.role === 'user';
  const sources = message.sources || [];
  return `<article class="message ${isUser ? 'user' : 'assistant'}">
    <div class="message-heading"><span class="avatar">${icon(isUser ? 'user' : 'spark')}</span><span>${isUser ? '我' : '工作记'}</span>${time(message.created_at)}</div>
    <div class="message-content">${isUser ? `<p class="prewrap">${esc(message.content)}</p>` : rich(message.content, sources, message.id)}</div>
    ${sources.length ? `<div class="message-sources">${sources.map((source, index) => `
      <button type="button" class="source-chip" data-action="message-source" data-id="${message.id}" data-index="${index}">
        ${esc(`S${index + 1} · ${source.filename} · ${source.locator || '原文'}`)}
      </button>`).join('')}</div>` : ''}
  </article>`;
}

function pendingJob(task) {
  return (task.jobs || []).find(job => ['queued', 'running'].includes(job.status));
}

function newest(items = []) {
  return [...items].sort((left, right) => (Number(right.version || right.id) || 0) - (Number(left.version || left.id) || 0));
}

function canDraftWithoutMessage(task) {
  return Boolean(task.brief?.trim() || task.documents?.some(document => document.status === 'ready'));
}

function renderJob(task) {
  const running = pendingJob(task);
  const job = running || newest(task.jobs)[0];
  if (!job || job.status === 'succeeded') return '';
  const label = jobLabels[job.kind] || '任务处理';
  if (running) return `<div class="run-status" role="status"><span class="spinner" aria-hidden="true"></span>${label}${job.status === 'queued' ? '已排队' : '进行中'}。可以继续编辑已有草稿。</div>`;
  if (job.status !== 'failed') return '';
  return `<div class="run-status error" role="status">${icon('info')}<span>${label}失败。${esc(job.error || '请重试。')}</span>
    ${(task.status === 'active' || job.kind === 'memory') && state.status?.model_ready
      ? itemButton(job.kind === 'memory' ? 'memory-run' : 'retry-run', '重试', { id: job.id, variant: 'small', disabled: state.busy.has('run') }) : ''}
  </div>`;
}

function renderChat(task) {
  const local = findTaskLocal(task.id);
  const job = pendingJob(task);
  const draftsFromContext = canDraftWithoutMessage(task);
  const needsMessage = local.mode === 'chat' || !draftsFromContext;
  const submitLabel = local.mode === 'chat' ? '发送' : task.drafts?.length ? '更新方向稿' : '生成方向稿';
  const modelProgress = downloadStatus(state.status);
  const guidance = !state.status?.model_ready
    ? `${modelProgress || '本机模型尚未连接'}。你仍可上传资料、编辑文档和归档。${itemButton('navigate', '查看设置', { data: 'data-page="settings"', variant: 'small low' })}`
    : local.mode === 'draft' && draftsFromContext
      ? '可根据任务说明或已解析的资料直接成稿，也可以填写本轮补充要求。'
      : '';
  const messageHtml = task.messages?.length ? task.messages.map(renderMessage).join('') : `
    <div class="chat-empty">
      <span class="avatar">${icon('chat')}</span>
      <h3>通过对话整理这次工作</h3>
      <p>可以附上资料，再说明需要梳理的内容和成稿格式。</p>
      ${task.status === 'active' ? itemButton('fill-prompt', '按资料梳理业务流程', { iconName: 'arrow', variant: 'small' }) : ''}
    </div>`;
  const composer = task.status === 'active' ? `
    <form id="composer" class="composer">
      <textarea id="message-input" name="message" aria-label="发给工作记的消息" placeholder="例如：根据上传资料生成工作汇报，并标明每个结论的出处…" maxlength="12000" ${needsMessage ? 'required' : ''}>${esc(local.message)}</textarea>
      <div class="composer-actions">
        <div class="action-row">
          ${itemButton('choose-files', '上传资料', { iconName: 'paperclip', variant: 'small low', disabled: state.busy.has('upload') })}
          <select name="mode" id="run-mode" aria-label="选择处理方式">
            <option value="draft" ${local.mode === 'draft' ? 'selected' : ''}>生成文档</option>
            <option value="chat" ${local.mode === 'chat' ? 'selected' : ''}>仅对话</option>
          </select>
        </div>
        <button type="submit" class="button primary" ${job || state.busy.has('run') || !state.status?.model_ready ? 'disabled' : ''}>${icon('send')}${submitLabel}</button>
      </div>
    </form>
    ${guidance ? `<p class="composer-hint">${guidance}</p>` : ''}
    <input type="file" id="document-input" aria-label="选择资料文件" accept=".txt,.md,.pdf,.docx,.xlsx,.csv" multiple hidden>` : '';
  return card('工作对话', 'chat', `<div class="messages" id="messages" aria-live="polite" aria-label="对话记录">${messageHtml}</div>${composer}${renderJob(task)}`);
}

function renderDraft(task) {
  const local = findTaskLocal(task.id);
  const drafts = newest(task.drafts);
  const archived = task.status === 'archived';
  const current = drafts.find(item => item.id === local.editor?.draftId) ||
    (archived ? drafts.find(item => item.id === task.archive?.draft_id) : null) || drafts[0];
  const actions = !archived
    ? itemButton('edit-draft', state.editDraft ? '预览' : (current ? '编辑' : '手动写作'), { iconName: 'edit', variant: 'small' }) : '';
  if (!current && !local.editor && !state.editDraft) {
    return card('工作文档', 'edit', empty('在对话中生成文档，或手动写作。每次保存会新增一个版本。'), actions);
  }
  const title = local.editor?.title ?? current?.title ?? task.title;
  const content = local.editor?.content ?? current?.content ?? '';
  const upstreamMessage = current?.source_message_id
    ? task.messages?.find(message => message.id === current.source_message_id) : null;
  const sourceMessage = upstreamMessage || (!local.editor?.dirty && current
    ? [...(task.messages || [])].reverse().find(message => message.role === 'assistant' &&
      message.content === content && message.created_at <= current.created_at) : null);
  const exportBase = current ? `/api/tasks/${task.id}/drafts/${current.id}/export?format=` : '';
  const body = state.editDraft && !archived ? `<form id="draft-form" class="stack">
    <label class="field">文档标题<input id="draft-title" name="title" value="${esc(title)}" maxlength="150" required></label>
    <label class="field">正文（Markdown）<textarea id="draft-content" class="draft-content" name="content" maxlength="60000" required>${esc(content)}</textarea></label>
    <div class="draft-meta"><span>${local.editor?.dirty ? '当前有未保存的修改' : '每次保存新增版本'}</span>
      <button type="submit" class="button primary small" ${state.busy.has('draft') ? 'disabled' : ''}>${icon('check')}保存版本</button></div>
  </form>` : `<div class="stack">
    <div class="draft-meta">${current ? badge(`版本 ${current.version}`, 'good') : ''}
      ${local.editor?.dirty ? badge('未保存', 'warn') : ''}
      ${exportBase ? linkButton(`${exportBase}md`, 'Markdown', 'download') + linkButton(`${exportBase}docx`, 'Word', 'download') : ''}
    </div>
    <h3>${esc(title)}</h3>
    ${content ? rich(content, sourceMessage?.sources, sourceMessage?.id) : '<p class="muted">文档正文为空。</p>'}
  </div>`;
  return card('工作文档', 'edit', `<div class="card-body">${body}</div>`, actions);
}

function renderArchiveSummary(task) {
  if (!task.archive) return '';
  const memoryReady = task.jobs?.some(job => job.kind === 'memory' && job.status === 'succeeded');
  const actions = memoryReady
    ? itemButton('navigate', '审核记忆', { iconName: 'knowledge', variant: 'small', data: 'data-page="knowledge"' })
    : itemButton('memory-run', '提炼可复用记忆', {
    iconName: 'spark', variant: 'small', disabled: Boolean(!state.status?.model_ready || pendingJob(task) || state.busy.has('run')),
  });
  const guidance = state.status?.model_ready
    ? '提炼结果进入知识与记忆，审核后可用于后续任务。'
    : '连接本机模型后可提炼记忆，也可以在知识与记忆中手动添加。';
  return card('归档摘要', 'archive', `<div class="card-body stack">
    <div class="small-text muted">归档时间 ${time(task.archive.created_at)}</div>
    <div class="prewrap">${esc(task.archive.summary || '该任务已归档。')}</div>
    <div class="small-text muted">${guidance}</div>
  </div>`, actions);
}

function renderDocuments(task) {
  const rows = (task.documents || []).map(doc => {
    const ready = doc.status === 'ready';
    return `<div class="mini-row">${icon('file')}<div class="mini-main">
      <div class="mini-title">${esc(doc.filename)}</div>
      <div class="mini-meta ${ready ? '' : 'error'}">${ready ? '已解析' : esc(doc.error || '解析失败，可重新上传。')}</div>
      <div class="mini-actions">
        ${ready ? itemButton('document-sources', '查看原文', { id: doc.id, variant: 'small low' }) : ''}
        ${linkButton(`/api/tasks/${task.id}/documents/${doc.id}/download`, '下载', 'download', 'small low')}
      </div>
    </div></div>`;
  }).join('');
  return card('任务资料', 'paperclip', `<div class="card-body mini-list">${rows || '<p class="small-text muted">支持 TXT、Markdown、PDF、Word、Excel 和 CSV。</p>'}</div>`,
    task.status === 'active' ? itemButton('choose-files', state.busy.has('upload') ? '上传中…' : '上传', { iconName: 'upload', variant: 'small low', disabled: state.busy.has('upload') }) : '');
}

function renderSuggestions(task) {
  const local = findTaskLocal(task.id);
  const memories = (task.suggestions?.memories || []).filter(memory => memory.status === 'approved');
  const skills = (task.suggestions?.skills || []).filter(skill => skill.enabled);
  const rows = [...memories.map(item => [item, 'memory']), ...skills.map(item => [item, 'skill'])].map(([item, kind]) => {
    const collection = kind === 'memory' ? local.memoryIds : local.skillIds;
    return `<div class="mini-row">
      <label class="mini-main check-row">
        <div class="mini-title"><input type="checkbox" data-reuse="${kind}" data-id="${item.id}" ${collection.includes(item.id) ? 'checked' : ''} ${task.status !== 'active' ? 'disabled' : ''}> ${esc(item.title)}</div>
        <div class="mini-meta">${esc(kind === 'skill' ? `技能 · v${item.version}` : memoryKinds[item.kind] || '记忆')}</div>
      </label>
      ${itemButton('reuse-detail', '查看', { id: item.id, variant: 'small low', data: `data-kind="${kind}"` })}
    </div>`;
  }).join('');
  return card('可复用的做法', 'layers', `<div class="card-body mini-list">${rows || '<p class="small-text muted">同业务的已审核记忆和已启用技能会出现在这里。</p>'}</div>`,
    itemButton('navigate', '知识库', { data: 'data-page="knowledge"', variant: 'small low' }));
}

function renderVersions(task) {
  const local = findTaskLocal(task.id);
  const drafts = newest(task.drafts);
  const selected = local.editor?.draftId ?? (task.status === 'archived' ? task.archive?.draft_id : null) ?? drafts[0]?.id;
  const rows = drafts.map(draft => `<div class="mini-row">${icon('file')}<div class="mini-main">
    <div class="mini-title">${esc(draft.title)}</div>
    <div class="mini-meta">v${draft.version} · ${time(draft.created_at)}</div>
    </div>${draft.id === selected
      ? badge('当前', 'good') : itemButton('view-draft', '查看', { id: draft.id, variant: 'small low' })}
  </div>`).join('');
  return card('文档版本', 'file', `<div class="card-body mini-list">${rows || '<p class="small-text muted">保存文档后会生成版本记录。</p>'}</div>`);
}

function renderHistory(task) {
  const events = [...(task.events || [])].sort((left, right) => String(right.created_at).localeCompare(String(left.created_at)));
  const rows = events.map(event => {
    const detail = typeof event.detail === 'string' ? event.detail : event.detail ? JSON.stringify(event.detail) : '';
    return `<li class="mini-row"><span class="trace-dot"></span><div class="mini-main">
      <div class="mini-title">${esc(eventLabels[event.kind] || detail || event.kind)}</div>
      <div class="mini-meta">${time(event.created_at)}${eventLabels[event.kind] && detail ? ` · ${esc(detail)}` : ''}</div>
    </div></li>`;
  }).join('');
  return card('工作留痕', 'clock', `<div class="card-body"><ol class="trace-list">${rows}</ol>${rows ? '' : '<p class="small-text muted">任务操作会自动记录。</p>'}</div>`);
}

function renderSync(task) {
  const sync = task.sync_document;
  if (!sync) return '';
  const label = sync.updated_by === 'codex' ? 'Codex' : 'WorkBuddy';
  return card('同步工作文档', 'file', `<div class="card-body stack">
    <div class="draft-meta">${badge(sync.work_id, 'good')} ${badge(`v${sync.revision}`)} ${esc(sync.category)} · ${label} · ${time(sync.updated_at)}</div>
    <details id="sync-preview" ${state.task?.id === task.id && document.querySelector('#sync-preview')?.open ? 'open' : ''}><summary>查看当前文档</summary>${sync.markdown ? rich(sync.markdown) : '<p class="muted">等待客户端提交第一版。</p>'}</details>
  </div>`);
}

function renderTask(task) {
  const archived = task.status === 'archived';
  const actions = !archived ? `
    ${itemButton('edit-task', '编辑任务', { iconName: 'edit' })}
    ${itemButton('archive-task', '完成并归档', { iconName: 'archive', variant: 'primary', disabled: Boolean(pendingJob(task)) })}
  ` : itemButton('navigate', '返回归档', { iconName: 'archive', data: 'data-page="archive"' }) +
    itemButton('similar-task', '创建同类任务', { iconName: 'plus', variant: 'primary' });
  const title = `<header class="page-heading">
    <div><h1>${esc(task.title)}</h1><div class="task-metadata">${badge(archived ? '已归档' : '进行中', archived ? '' : 'good')}
      ${task.business_type ? `<span>${esc(task.business_type)}</span>` : ''}<span>更新于 ${time(task.updated_at)}</span></div>
    </div><div class="action-row">${actions}</div>
  </header>`;
  const brief = task.brief ? `<section class="card brief-text" aria-label="任务说明">${esc(task.brief)}</section>` : '';
  return `${title}<div class="workbench">
    <div class="main-work">${brief}${renderSync(task)}${renderArchiveSummary(task)}${renderChat(task)}${renderDraft(task)}</div>
    <aside class="context" aria-label="任务资料和记录">${renderDocuments(task)}${renderSuggestions(task)}${renderVersions(task)}${renderHistory(task)}</aside>
  </div>`;
}

function renderArchive() {
  const query = state.archiveQuery.toLocaleLowerCase();
  const tasks = state.tasks.filter(task => task.status === 'archived' &&
    [task.title, task.business_type, task.brief].some(value => String(value || '').toLocaleLowerCase().includes(query)));
  const rows = tasks.map(task => `<article class="record-card card">
    <div class="record-top"><h2>${esc(task.title)}</h2>${badge('已归档', 'good')}</div>
    <p class="prewrap muted record-body">${esc(task.brief || '无任务说明。')}</p>
    <div class="small-text muted">${esc(task.business_type || '通用')} · ${time(task.updated_at)}</div>
    <div class="action-row">${itemButton('open-task', '查看记录', { id: task.id, iconName: 'arrow', variant: 'small' })}
      ${linkButton(`/desk#WK-${task.id}`, '在调度台继续', 'layers', 'small')}</div>
  </article>`).join('');
  return `${heading('工作归档', '查找已完成的任务、历史对话、资料和文档版本。')}
    <section class="collection">
      <div class="collection-toolbar"><label class="search-box">${icon('search')}
        <input id="archive-search" type="search" aria-label="搜索归档" placeholder="按标题、业务类型或任务说明搜索" value="${esc(state.archiveQuery)}" autocomplete="off"></label>
      </div>
      ${rows ? `<div class="collection-grid">${rows}</div>` : `<div class="card">${empty(query ? '没有匹配的归档任务。' : '完成任务后，归档记录会显示在这里。')}</div>`}
    </section>`;
}

function renderKnowledge() {
  const query = state.memoryQuery.trim().toLocaleLowerCase();
  const rows = state.memories.filter(item =>
    (!state.memoryStatus || state.memoryStatus === item.status) &&
    [item.title, item.content, item.business_type].some(value => String(value || '').toLocaleLowerCase().includes(query))).map(memory => {
    const actions = [itemButton('edit-memory', '编辑', { id: memory.id, iconName: 'edit', variant: 'small' })];
    if (memory.status !== 'approved') actions.push(itemButton('approve-memory', '确认并启用', { id: memory.id, iconName: 'check', variant: 'small primary' }));
    if (memory.status !== 'dismissed') actions.push(itemButton('dismiss-memory', memory.status === 'pending' ? '不采纳' : '停用', { id: memory.id, variant: 'small' }));
    if (memory.source_task_id != null) actions.push(itemButton('open-task', '来源任务', { id: memory.source_task_id, variant: 'small low' }));
    return `<article class="record-card card">
      <div class="record-top"><h2>${esc(memory.title)}</h2>${badge(memoryStatuses[memory.status] || memory.status, memory.status === 'approved' ? 'good' : memory.status === 'pending' ? 'warn' : '')}</div>
      <div class="small-text muted">${esc(memoryKinds[memory.kind] || memory.kind)} · ${esc(memory.business_type || '通用')}</div>
      <div class="record-body">${rich(memory.content)}</div>
      ${memory.used_by?.length ? `<div class="record-body small-text"><strong>引用任务</strong><ul>${memory.used_by.map(task => `<li><a href="/desk#WK-${task.id}">WK-${task.id} · ${esc(task.title)}</a></li>`).join("")}</ul></div>` : ""}
      <div class="action-row">${actions.join('')}</div>
    </article>`;
  }).join('');
  const options = Object.entries(memoryStatuses).map(([key, label]) => `<option value="${key}" ${state.memoryStatus === key ? 'selected' : ''}>${label}</option>`).join('');
  return `${heading('知识与记忆', '审核从任务中提炼的流程和偏好，或手动添加能复用的做法。',
    itemButton('new-memory', '新增记忆', { iconName: 'plus', variant: 'primary' }))}
    <section class="collection"><div class="collection-toolbar">
      <label class="search-box">${icon('search')}<input id="memory-search" aria-label="搜索记忆" placeholder="搜索流程与偏好" type="search" value="${esc(state.memoryQuery)}" autocomplete="off"></label>
      <select id="memory-status-filter" aria-label="按状态筛选"><option value="">全部状态</option>${options}</select>
    </div>
    ${rows ? `<div class="collection-grid">${rows}</div>` : `<div class="card">${empty('当前没有匹配的记忆。')}</div>`}
    </section>`;
}

function renderSkills() {
  const rows = state.skills.map(skill => `<article class="record-card card">
    <div class="record-top"><h2>${esc(skill.title)}</h2>${badge(skill.enabled ? '已启用' : '已停用', skill.enabled ? 'good' : '')}</div>
    <div class="small-text muted">版本 ${skill.version} · ${esc(skill.business_type || '通用')}</div>
    <p class="prewrap muted record-body">${esc(skill.description || '暂无技能说明。')}</p>
    <div class="action-row">
      ${itemButton('edit-skill', '编辑', { id: skill.id, iconName: 'edit', variant: 'small' })}
      ${itemButton('toggle-skill', skill.enabled ? '停用' : '启用', { id: skill.id, variant: 'small' })}
      ${itemButton('skill-versions', '查看版本', { id: skill.id, variant: 'small low' })}
      ${linkButton(`/api/skills/${skill.id}/export`, '下载 SKILL.md', 'download', 'small low')}
    </div>
  </article>`).join('');
  return `${heading('技能库', '维护能在多次任务中使用的工作步骤、输出格式和检查项。',
    linkButton('/api/skills/export', '导出技能库', 'download', '') +
    itemButton('new-skill', '新建技能', { iconName: 'plus', variant: 'primary' }))}
    ${rows ? `<div class="collection-grid">${rows}</div>` : `<div class="card">${empty('暂无自定义技能。可以把一套常用步骤保存为技能。')}</div>`}`;
}

function renderSettings() {
  const status = state.status;
  return `${heading('设置', '查看模型状态，备份或恢复本机工作资料。')}
    <div class="settings-grid">
      ${card('模型与数据', 'settings', `<div class="card-body stack">
        <div>${badge(status?.model_ready ? '本机模型已连接' : downloadStatus(status) || '本机模型尚未连接', status?.model_ready ? 'good' : 'warn')}</div>
        <p class="muted">${status?.model_ready ? `当前模型 ${esc(status.model || '已连接的模型')}。发送对话、生成文档和提炼记忆时，工作台会调用当前模型。` : '请等待本机模型下载完成并启动。连接后即可对话、自动成稿和提炼记忆。'}</p>
        <p class="small-text muted">本机模型随启动脚本启动。自定义模型连接时，配置保存在服务端。</p>
        ${status?.data_dir ? `<div class="small-text muted">数据目录 <span class="prewrap">${esc(status.data_dir)}</span></div>` : ''}
        <div>${itemButton('refresh-status', '刷新状态', { variant: 'small' })}</div>
      </div>`)}
      ${card('备份与恢复', 'archive', `<div class="card-body stack">
        <p class="muted">备份包含本机任务、资料、文档及知识。恢复会解包到独立目录，当前工作区仍可继续使用。</p>
        <div class="action-row">${linkButton('/api/backup', '下载备份', 'download', '')}
          ${itemButton('restore-backup', '恢复备份', { iconName: 'upload' })}</div>
      </div>`)}
    </div>`;
}

function drawContent() {
  const node = document.querySelector('#content');
  const messageArea = document.querySelector('#messages');
  const scrollTop = messageArea?.scrollTop;
  const atEnd = !messageArea || messageArea.scrollHeight - messageArea.clientHeight - messageArea.scrollTop < 60;
  const pages = { home: renderHome, archive: renderArchive, knowledge: renderKnowledge, skills: renderSkills, settings: renderSettings };
  const page = state.route.page;
  let view = page === 'task'
    ? state.task ? renderTask(state.task) : `<div class="card">${empty(state.error ? '无法显示这个任务。' : '正在打开任务…')}</div>`
    : pages[page]();
  if (state.error) view = `<div class="stack"><div>${notice(state.error, 'error')}</div><div>${view}</div></div>`;
  setContent(node, view);
  const next = document.querySelector('#messages');
  if (next) next.scrollTop = atEnd ? next.scrollHeight : scrollTop;
}

function labeledInput(name, label, value = '', attrs = '') {
  return `<label class="field">${esc(label)}<input name="${name}" value="${esc(value)}" ${attrs}></label>`;
}

function labeledArea(name, label, value = '', attrs = '') {
  return `<label class="field">${esc(label)}<textarea name="${name}" ${attrs}>${esc(value)}</textarea></label>`;
}

function businessType(value) {
  const known = [...new Set(['通用', ...prompts.map(prompt => prompt[1]), ...state.tasks.map(task => task.business_type), ...state.skills.map(skill => skill.business_type), ...state.memories.map(item => item.business_type)])].filter(Boolean);
  return `${labeledInput('business_type', '业务类型', value || '通用', 'list="business-types" required maxlength="100"')}
    <datalist id="business-types">${known.map(type => `<option value="${esc(type)}"></option>`).join('')}</datalist>`;
}

function showDialog(title, body) {
  dialog.innerHTML = `<header class="dialog-heading"><h2 id="dialog-title">${esc(title)}</h2>
    ${itemButton('close-dialog', '关闭', { iconName: 'close', hideLabel: true, variant: 'icon-only small' })}</header>
    <div class="dialog-body">${body}</div>`;
  dialog.setAttribute('aria-labelledby', 'dialog-title');
  if (!dialog.open) dialog.showModal();
  dialog.querySelector('input:not([type=hidden]), textarea, select')?.focus();
}

function dialogForm(type, submit, fields) {
  return `<form class="stack" data-dialog-form="${type}">${fields}
    <div data-form-error hidden></div>
    <div class="dialog-actions">${itemButton('close-dialog', '取消')}
      <button class="button primary" type="submit">${esc(submit)}</button>
    </div>
  </form>`;
}

function taskDialog(task, promptIndex, reuseSource) {
  const prompt = reuseSource ? ['', reuseSource.business_type, ''] : prompts[promptIndex];
  showDialog(task ? '编辑任务' : '新建任务', dialogForm('task', task ? '保存任务' : '创建任务', `
    <input type="hidden" name="id" value="${task?.id || ''}">
    ${labeledInput('title', '任务标题', task?.title || prompt?.[0], 'required maxlength="150" placeholder="例如：本月项目进展汇报"')}
    ${businessType(task?.business_type || prompt?.[1])}
    ${labeledArea('brief', '任务说明', task?.brief || prompt?.[2], 'maxlength="12000" placeholder="写下目标、材料范围或交付要求"')}
  `));
}

function memoryDialog(memory) {
  showDialog(memory ? '编辑记忆' : '新增记忆', dialogForm('memory', memory ? '保存修改' : '保存为待审核', `
    <input type="hidden" name="id" value="${memory?.id || ''}">
    ${labeledInput('title', '记忆标题', memory?.title, 'required maxlength="150"')}
    <label class="field">记忆类型<select name="kind">
      ${Object.entries(memoryKinds).map(([value, label]) => `<option value="${value}" ${memory?.kind === value ? 'selected' : ''}>${label}</option>`).join('')}
    </select></label>
    ${businessType(memory?.business_type)}
    ${labeledArea('content', '可复用做法', memory?.content, 'required maxlength="4500" placeholder="说明适用情境、步骤或希望保持的习惯"')}
  `));
}

function skillDialog(skill, version) {
  const fields = version || skill;
  showDialog(skill ? '编辑技能' : '新建技能', dialogForm('skill', skill ? '保存新版本' : '创建技能', `
    <input type="hidden" name="id" value="${skill?.id || ''}">
    ${labeledInput('title', '技能名称', fields?.title, 'required maxlength="150"')}
    ${labeledArea('description', '使用说明', fields?.description, 'maxlength="500" placeholder="什么时候使用这项技能？"')}
    ${businessType(fields?.business_type)}
    ${labeledArea('content', '技能步骤（Markdown）', fields?.content, 'required maxlength="10000" placeholder="编写工作步骤、期望输出与检查项"')}
    <label class="field"><span><input type="checkbox" name="enabled" ${skill?.enabled ? 'checked' : ''}> 启用后向同业务任务推荐</span></label>
  `));
}

function archiveDialog(task) {
  const local = findTaskLocal(task.id);
  if (local.editor?.dirty) {
    state.editDraft = true;
    drawContent();
    document.querySelector('#draft-title')?.focus();
    notify('文档有未保存的修改，请先保存版本再归档。');
    return;
  }
  const drafts = newest(task.drafts);
  showDialog('完成并归档', dialogForm('archive', '确认归档', `
    <p class="muted">对话、资料、文档版本和操作记录会保留在工作归档中。</p>
    ${drafts.length ? `<label class="field">归档文档版本<select name="draft_id">
      ${drafts.map(draft => `<option value="${draft.id}" ${local.editor?.draftId === draft.id ? 'selected' : ''}>v${draft.version} · ${esc(draft.title)}</option>`).join('')}
    </select></label>` : '<p class="muted small-text">本次任务没有已保存的文档，仍可归档工作记录。</p>'}
    ${state.status?.model_ready
      ? '<p class="small-text muted">归档后会自动提炼可复用记忆，稍后由你审核。</p>'
      : '<p class="small-text muted">连接本机模型后，可打开归档任务并提炼记忆。</p>'}
  `));
}

function restoreDialog() {
  showDialog('恢复备份', dialogForm('restore', '恢复到新目录', `
    <p class="muted">请选择从工作记下载的 ZIP。完成后会显示恢复位置。</p>
    <label class="field">备份文件<input required type="file" name="file" accept=".zip,application/zip"></label>
  `));
}

function renderSource(source, taskId) {
  showDialog(source.filename || '查看引用原文', `<div class="stack">
    <p class="muted small-text">${esc(source.locator || '文档片段')}</p>
    <div class="source-text" tabindex="0">${esc(source.text)} </div>
    ${source.source_kind === 'sync' ? '' : `<div class="dialog-actions">${linkButton(`/api/tasks/${taskId}/documents/${source.document_id}/download`, '下载原始资料', 'download', '')}</div>`}
  </div>`);
}

async function documentSources(taskId, documentId) {
  const doc = state.task.documents.find(item => item.id === documentId);
  showDialog(doc?.filename || '资料原文', '<p class="muted">正在读取原文…</p>');
  try {
    const { sources } = await api(`/api/tasks/${taskId}/documents/${documentId}/sources`);
    if (!dialog.open) return;
    showDialog(doc?.filename || '资料原文', `<div class="stack">
      ${sources.length ? sources.map(source => `<section class="tight-stack">
        <h3 class="small-text muted">${esc(source.locator || '文档片段')}</h3>
        <div class="source-text" tabindex="0">${esc(source.text)}</div>
      </section>`).join('') : '<p class="muted">暂无可显示原文。</p>'}
      <div class="dialog-actions">${linkButton(`/api/tasks/${taskId}/documents/${documentId}/download`, '下载原始资料', 'download', '')}</div>
    </div>`);
  } catch (error) {
    if (dialog.open) showDialog(doc?.filename || '资料原文', notice(error.message, 'error'));
  }
}

async function refreshTasks(query) {
  const suffix = query ? `?q=${encodeURIComponent(query)}` : '';
  const data = await api(`/api/tasks${suffix}`);
  if (query) {
    if (state.sidebarQuery.trim() !== query) return;
    state.searchTasks = data.tasks;
  } else {
    state.tasks = data.tasks;
  }
  drawSidebar();
  if (['home', 'archive'].includes(state.route.page)) drawContent();
}

async function refreshStatus(options) {
  const next = await api('/api/status', options);
  const previous = state.status;
  if (previous?.data_dir === next.data_dir && previous?.model_ready === next.model_ready &&
    previous?.model === next.model && downloadStatus(previous) === downloadStatus(next)) return;
  state.status = next;
  if (previous && previous.data_dir !== next.data_dir && state.route.page === 'task') {
    await routeChange();
    return;
  }
  drawShell();
}

async function refreshCollection(page) {
  if (!['knowledge', 'skills'].includes(page)) return;
  const result = await api(page === 'knowledge' ? '/api/memories' : '/api/skills');
  if (page === 'knowledge') state.memories = result.memories;
  else state.skills = result.skills;
  drawShell();
}

function addPoll(task) {
  window.clearTimeout(polling);
  if (!task || state.route.id !== task.id || (!pendingJob(task) && task.status !== 'active')) return;
  polling = window.setTimeout(async () => {
    if (state.route.id !== task.id) return;
    try {
      if (!pendingJob(task)) {
        const { revision } = await api(`/api/tasks/${task.id}/sync-revision`);
        if (revision === (state.task?.sync_document?.revision ?? null)) {
          if (state.route.id === task.id) addPoll(state.task);
          return;
        }
      }
      await refreshTask(task.id);
    } catch (error) {
      if (pendingJob(task)) {
        state.error = error.message;
        drawContent();
      }
      if (state.route.id === task.id) addPoll(state.task);
    }
  }, pendingJob(task) ? 850 : 3000);
}

async function refreshTask(id) {
  const request = ++state.taskRequest;
  const task = await api(`/api/tasks/${id}`);
  if (state.route.page !== 'task' || state.route.id !== id || state.taskRequest !== request) return task;
  const previous = state.task;
  const draftChanged = task.drafts?.length > (previous?.drafts?.length || 0);
  const local = findTaskLocal(id);
  if (draftChanged && previous && !local.editor?.dirty) {
    const current = newest(task.drafts)[0];
    local.editor = state.editDraft
      ? { draftId: current.id, title: current.title, content: current.content, dirty: false }
      : null;
    storeLocal(id);
  }
  if (previous?.id === task.id && pendingJob(previous) && !pendingJob(task)) {
    const completedJob = task.jobs.find(job => job.id === pendingJob(previous).id);
    if (completedJob?.kind === 'memory' && completedJob.status === 'succeeded') {
      notify('记忆提炼已完成，可以在知识与记忆中审核。');
      refreshCollection('knowledge').catch(() => {});
    }
  }
  state.task = task;
  state.error = '';
  drawShell();
  addPoll(task);
  return task;
}

async function routeChange() {
  const next = readRoute();
  const serial = ++state.viewRequest;
  state.route = next;
  state.error = '';
  state.task = null;
  state.editDraft = next.page === 'task' && Boolean(findTaskLocal(next.id).editor?.dirty);
  state.mobileOpen = false;
  window.clearTimeout(polling);
  drawShell();
  window.scrollTo(0, 0);
  try {
    if (next.page === 'task') await refreshTask(next.id);
    if (next.page === 'knowledge' || next.page === 'skills') await refreshCollection(next.page);
    if (next.page === 'settings') await refreshStatus();
  } catch (error) {
    if (serial !== state.viewRequest) return;
    state.error = error.message;
    drawShell();
  }
}

async function withBusy(key, operation) {
  if (state.busy.has(key)) return;
  state.busy.add(key);
  drawContent();
  try {
    await operation();
  } finally {
    state.busy.delete(key);
    drawContent();
  }
}

async function sendRun(task, retryJobId) {
  const local = findTaskLocal(task.id);
  const message = local.message.trim();
  if (!retryJobId && !message && (local.mode !== 'draft' || !canDraftWithoutMessage(task))) return;
  const payload = {
    message: retryJobId ? '' : message,
    mode: local.mode,
    memory_ids: local.memoryIds.filter(id => task.suggestions?.memories?.some(memory => memory.id === id && memory.status === 'approved')),
    skill_ids: local.skillIds.filter(id => task.suggestions?.skills?.some(skill => skill.id === id && skill.enabled)),
  };
  if (retryJobId) payload.retry_job_id = retryJobId;
  await withBusy('run', async () => {
    await api(`/api/tasks/${task.id}/runs`, { method: 'POST', body: payload });
    if (!retryJobId && local.message.trim() === message) {
      local.message = '';
      storeLocal(task.id);
    }
    await refreshTask(task.id);
  });
}

async function requestMemory(taskId) {
  await withBusy('run', async () => {
    await api(`/api/tasks/${taskId}/memory-run`, { method: 'POST' });
    await refreshTask(taskId);
  });
}

async function uploadFiles(task, files) {
  await withBusy('upload', async () => {
    let uploaded = 0;
    const failures = [];
    for (const file of files) {
      const payload = new FormData();
      payload.set('file', file);
      try {
        const doc = await api(`/api/tasks/${task.id}/documents`, { method: 'POST', body: payload });
        if (doc.status === 'failed') failures.push(`${file.name}：${doc.error || '文件解析失败'}`);
        else uploaded += 1;
      } catch (error) {
        failures.push(`${file.name}：${error.message}`);
      }
    }
    if (uploaded) notify(`已上传 ${uploaded} 份资料。`);
    if (failures.length) notify(failures.join('；'), 'error');
    await refreshTask(task.id);
    void refreshTasks().catch(() => {});
  });
}

async function saveDraft(task, fields) {
  const local = findTaskLocal(task.id);
  const sourceId = local.editor?.draftId;
  await withBusy('draft', async () => {
    const saved = await api(`/api/tasks/${task.id}/drafts`, {
      method: 'POST',
      body: {
        title: fields.get('title').trim(), content: fields.get('content'),
        ...(sourceId ? { source_draft_id: sourceId } : {}),
      },
    });
    if (local.editor?.title === fields.get('title') && local.editor?.content === fields.get('content')) {
      local.editor = { draftId: saved.id, title: saved.title, content: saved.content, dirty: false };
      if (state.route.id === task.id) state.editDraft = false;
    }
    storeLocal(task.id);
    await refreshTask(task.id);
    notify(`已保存版本 ${saved.version}。`);
  });
}

function selectDraft(task, draftId) {
  const local = findTaskLocal(task.id);
  const setDraft = () => {
    const draft = task.drafts?.find(item => item.id === draftId);
    if (!draft) return;
    local.editor = { draftId, title: draft.title, content: draft.content, dirty: false };
    state.editDraft = false;
    storeLocal(task.id);
    drawContent();
  };
  if (!local.editor?.dirty) {
    setDraft();
    return;
  }
  showDialog('查看历史版本', `<div class="stack"><p>当前文档仍有未保存的修改。可以先保存，或放弃修改后查看版本。</p>
    <div class="dialog-actions">${itemButton('close-dialog', '返回保存')}${itemButton('discard-draft', '放弃修改并查看', { id: draftId, variant: 'primary' })}</div></div>`);
}

async function submitDialog(form) {
  const submit = form.querySelector('button[type="submit"]');
  const errorBox = form.querySelector('[data-form-error]');
  const fields = new FormData(form);
  const id = fields.get('id');
  const string = key => String(fields.get(key) ?? '').trim();
  const type = form.dataset.dialogForm;
  submit.disabled = true;
  errorBox.hidden = true;
  try {
    if (type === 'task') {
      const task = await api(id ? `/api/tasks/${id}` : '/api/tasks', {
        method: id ? 'PATCH' : 'POST', body: { title: string('title'), business_type: string('business_type'), brief: string('brief') },
      });
      dialog.close();
      if (state.route.id === task.id) {
        state.task = task;
        drawShell();
      } else navigate('task', task.id);
      void refreshTasks().catch(error => notify(error.message, 'error'));
    } else if (type === 'memory' || type === 'skill') {
      const endpoint = `/api/${type === 'memory' ? 'memories' : 'skills'}${id ? `/${id}` : ''}`;
      const shared = { title: string('title'), business_type: string('business_type'), content: string('content') };
      const extra = type === 'memory' ? { kind: string('kind') } : { description: string('description'), enabled: fields.has('enabled') };
      await api(endpoint, { method: id ? 'PATCH' : 'POST', body: { ...shared, ...extra } });
      dialog.close();
      await refreshCollection(type === 'memory' ? 'knowledge' : 'skills');
      notify(type === 'memory' && !id ? '记忆已保存，等待审核。' : '修改已保存。');
    } else if (type === 'archive') {
      const taskId = state.route.id;
      const draftId = fields.get('draft_id');
      await api(`/api/tasks/${taskId}/archive`, { method: 'POST', body: draftId ? { draft_id: Number(draftId) } : {} });
      findTaskLocal(taskId).editor = null;
      storeLocal(taskId);
      dialog.close();
      notify('任务已归档。');
      await refreshTask(taskId);
      void refreshTasks().catch(error => notify(error.message, 'error'));
    } else if (type === 'restore') {
      const { restored_dir: directory } = await api('/api/backup/restore', { method: 'POST', body: fields });
      showDialog('备份已恢复', `<div class="stack"><p>恢复位置</p><div class="source-text" tabindex="0">${esc(directory)}</div>
        <p class="muted">重启服务时，将 PERSONAL_WORKBENCH_DATA 设置为此目录即可打开恢复的工作区。</p>
        <div class="dialog-actions">${itemButton('close-dialog', '完成', {variant: 'primary'})}</div></div>`);
    }
  } catch (error) {
    if (dialog.open && dialog.contains(errorBox)) {
      errorBox.innerHTML = notice(error.message, 'error');
      errorBox.hidden = false;
      errorBox.setAttribute('role', 'alert');
    } else notify(error.message, 'error');
  } finally {
    submit.disabled = false;
  }
}

function showSkillVersions(skill) {
  const entries = newest(skill.versions);
  showDialog(`${skill.title} · 版本记录`, `<div class="stack">
    ${entries.length ? entries.map(version => `<section class="card">
      <div class="card-heading"><h3>v${version.version} · ${esc(version.title)}</h3>${version.version === skill.version ? badge('当前', 'good') : ''}</div>
      <div class="card-body stack">
        <p class="muted small-text">${time(version.created_at)}</p>
        <p class="muted prewrap">${esc(version.description)}</p>
        <div class="source-text">${esc(version.content)}</div>
        ${version.version === skill.version ? '' : `<div>${itemButton('copy-skill-version', '以此版本编辑', { id: skill.id, data: `data-version="${version.version}"`, variant: 'small' })}</div>`}
      </div>
    </section>`).join('') : '<p>暂无历史版本。</p>'}
  </div>`);
}

function showReuseDetails(task, kind, id) {
  const entry = (kind === 'memory' ? task.suggestions?.memories : task.suggestions?.skills)?.find(item => item.id === id);
  if (!entry) return;
  showDialog(entry.title, `<div class="stack">
    <p class="muted small-text">${esc(kind === 'memory' ? memoryKinds[entry.kind] || '记忆' : `技能 · v${entry.version}`)} · ${esc(entry.business_type || '通用')}</p>
    ${entry.description ? `<p class="muted">${esc(entry.description)}</p>` : ''}
    <div class="source-text">${rich(entry.content)}</div>
    ${entry.source_task_id != null ? `<div class="dialog-actions">${itemButton('open-task', '查看来源任务', { id: entry.source_task_id, iconName: 'arrow' })}</div>` : ''}
  </div>`);
}

function startDraftEdit(task) {
  const local = findTaskLocal(task.id);
  state.editDraft = !state.editDraft;
  if (state.editDraft && !local.editor) {
    const draft = newest(task.drafts)[0];
    local.editor = { draftId: draft?.id, title: draft?.title || task.title, content: draft?.content || '', dirty: false };
    storeLocal(task.id);
  }
  drawContent();
  if (state.editDraft) document.querySelector('#draft-content')?.focus();
}

async function runAction(target) {
  const { action, page, kind, index, version } = target.dataset;
  const id = Number(target.dataset.id);
  const task = state.task;
  const taskId = task?.id;
  if (action === 'navigate') navigate(page);
  else if (action === 'open-task') {
    if (dialog.open) dialog.close();
    navigate('task', id);
  } else if (action === 'toggle-menu') {
    state.mobileOpen = !state.mobileOpen;
    drawShell();
    document.querySelector(state.mobileOpen ? '#sidebar .mobile-menu' : '#menu-open')?.focus();
  } else if (action === 'new-task') {
    state.mobileOpen = false;
    drawShell();
    taskDialog(null, id);
  } else if (action === 'edit-task' && task) taskDialog(task);
  else if (action === 'similar-task' && task) taskDialog(null, undefined, task);
  else if (action === 'close-dialog') dialog.close();
  else if (action === 'choose-files') document.querySelector('#document-input')?.click();
  else if (action === 'edit-draft' && task) startDraftEdit(task);
  else if (action === 'view-draft' && task) selectDraft(task, id);
  else if (action === 'discard-draft' && task) {
    findTaskLocal(task.id).editor = null;
    dialog.close();
    selectDraft(task, id);
  } else if (action === 'fill-prompt' && task) {
    const local = findTaskLocal(task.id);
    if (!local.message.trim()) {
      local.message = task.brief || '请根据我上传的材料梳理业务流程、涉及角色、输入输出，以及还需确认的事项，并标出出处。';
      storeLocal(taskId);
      drawContent();
    }
    document.querySelector('#message-input')?.focus();
  } else if (action === 'message-source' && task) {
    const source = task.messages?.find(message => message.id === id)?.sources?.[Number(index)];
    if (source) renderSource(source, taskId);
  } else if (action === 'document-sources' && task) await documentSources(taskId, id);
  else if (action === 'reuse-detail' && task) showReuseDetails(task, kind, id);
  else if (action === 'retry-run' && task) await sendRun(task, id);
  else if (action === 'archive-task' && task) archiveDialog(task);
  else if (action === 'memory-run' && task) await requestMemory(taskId);
  else if (action === 'new-memory') memoryDialog(null);
  else if (action === 'edit-memory') memoryDialog(state.memories.find(memory => memory.id === id));
  else if (action === 'approve-memory' || action === 'dismiss-memory') {
    await api(`/api/memories/${id}`, {
      method: 'PATCH', body: { status: action === 'approve-memory' ? 'approved' : 'dismissed' },
    });
    await refreshCollection('knowledge');
    notify(action === 'approve-memory' ? '记忆已启用。' : '记忆已停用。');
  } else if (action === 'new-skill') skillDialog(null);
  else if (['edit-skill', 'toggle-skill', 'skill-versions', 'copy-skill-version'].includes(action)) {
    const skill = state.skills.find(item => item.id === id);
    if (!skill) return;
    if (action === 'edit-skill') skillDialog(skill);
    else if (action === 'skill-versions') showSkillVersions(skill);
    else if (action === 'copy-skill-version') skillDialog(skill, skill.versions?.find(item => item.version === Number(version)));
    else {
      await api(`/api/skills/${id}`, { method: 'PATCH', body: { enabled: !skill.enabled } });
      await refreshCollection('skills');
      notify(skill.enabled ? '技能已停用。' : '技能已启用。');
    }
  } else if (action === 'restore-backup') restoreDialog();
  else if (action === 'refresh-status') {
    await refreshStatus();
    notify('模型状态已刷新。');
  }
}

function handleInput(element) {
  if (element.id === 'task-search') {
    state.sidebarQuery = element.value;
    window.clearTimeout(searchDelay);
    const query = element.value.trim();
    if (!query) drawSidebar();
    else searchDelay = window.setTimeout(() => refreshTasks(query).catch(error => notify(error.message, 'error')), 180);
  } else if (element.id === 'archive-search') {
    state.archiveQuery = element.value;
    drawContent();
  } else if (element.id === 'memory-search') {
    state.memoryQuery = element.value;
    drawContent();
  } else if (state.route.page === 'task' && state.task) {
    const local = findTaskLocal(state.task.id);
    if (element.id === 'message-input') {
      local.message = element.value;
      storeLocal(state.task.id);
    } else if (element.id === 'draft-title' || element.id === 'draft-content') {
      if (!local.editor) return;
      local.editor[element.id === 'draft-title' ? 'title' : 'content'] = element.value;
      local.editor.dirty = true;
      const indicator = document.querySelector('#draft-form .draft-meta > span');
      if (indicator) indicator.textContent = '当前有未保存的修改';
      storeLocal(state.task.id);
    }
  }
}

function handleChange(element) {
  if (element.id === 'task-category-filter') {
    state.taskCategory = element.value;
    drawSidebar();
  }
  if (element.id === 'memory-status-filter') {
    state.memoryStatus = element.value;
    drawContent();
  }
  if (state.route.page !== 'task' || !state.task) return;
  const task = state.task;
  const local = findTaskLocal(task.id);
  if (element.id === 'document-input') {
    const files = [...element.files];
    if (files.length) void uploadFiles(task, files).catch(error => notify(error.message, 'error'));
    if (element.isConnected) element.value = '';
  } else if (element.id === 'run-mode') {
    local.mode = element.value;
    storeLocal(task.id);
    drawContent();
  } else if (element.dataset.reuse) {
    const collectionKey = element.dataset.reuse === 'memory' ? 'memoryIds' : 'skillIds';
    const id = Number(element.dataset.id);
    local[collectionKey] = element.checked
      ? [...new Set([...local[collectionKey], id])] : local[collectionKey].filter(item => item !== id);
    storeLocal(task.id);
  }
}

function handleSubmit(event) {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  event.preventDefault();
  if (form.dataset.dialogForm) {
    void submitDialog(form);
    return;
  }
  const task = state.task;
  if (!task) return;
  if (form.id === 'composer') void sendRun(task).catch(error => notify(error.message, 'error'));
  if (form.id === 'draft-form') void saveDraft(task, new FormData(form)).catch(error => notify(error.message, 'error'));
}

async function start() {
  initializeShell();
  document.addEventListener('click', event => {
    const action = event.target.closest('[data-action]');
    if (action) {
      void runAction(action).catch(error => notify(error.message, 'error'));
    } else if (state.mobileOpen && !event.target.closest('#sidebar')) {
      state.mobileOpen = false;
      drawShell();
    }
  });
  document.addEventListener('input', event => handleInput(event.target));
  document.addEventListener('change', event => handleChange(event.target));
  document.addEventListener('submit', handleSubmit);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && state.mobileOpen && !dialog.open) {
      state.mobileOpen = false;
      drawShell();
      document.querySelector('#menu-open')?.focus();
    }
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && event.target.id === 'message-input') {
      const form = event.target.form;
      const submit = form?.querySelector('[type="submit"]:enabled');
      if (submit) {
        event.preventDefault();
        form.requestSubmit(submit);
      }
    }
  });
  window.addEventListener('hashchange', () => {
    if (dialog.open) dialog.close();
    void routeChange();
  });
  const initialStatus = refreshStatus({ signal: AbortSignal.timeout(1800) }).catch(error => error);
  const collections = Promise.allSettled([refreshTasks(), refreshCollection('knowledge')]);
  const statusError = await initialStatus;
  await routeChange();
  const outcomes = await collections;
  const result = outcomes.find(outcome => outcome.status === 'rejected');
  if (result || statusError && !state.status) {
    state.error ||= (result?.reason || statusError).message;
    drawContent();
  }
  window.setInterval(() => {
    if (document.visibilityState === 'visible') {
      void refreshStatus({ signal: AbortSignal.timeout(1800) }).catch(() => {});
      void refreshTasks().catch(() => {});
      if (state.sidebarQuery.trim()) void refreshTasks(state.sidebarQuery.trim()).catch(() => {});
    }
  }, 8000);
}

void start().catch(error => notify(error.message, 'error'));
