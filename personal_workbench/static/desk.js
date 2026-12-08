const byId = id => document.getElementById(id);
const state = { spaces: [], task: null, providers: {}, source: null, archive: false, request: '', steps: '', memories: new Set(), provider: '', sending: false, navigation: 0, intent: null, issue: '', pendingReload: null, refreshing: false };
const active = ['queued', 'sending', 'running', 'waiting', 'uncertain'];
const labels = {queued:'已排队',sending:'正在连接',running:'正在执行',waiting:'等待确认',uncertain:'状态待核实',succeeded:'本轮完成',failed:'失败',offline:'助理离线',authorization:'需要授权'};
const tools = {codex:'Codex',workbuddy:'WorkBuddy'};
const flow = ['准备材料', '执行任务', '回传成果', '待结束', '已归档'];
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[char]);
const when = value => value ? new Date(value).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}) : '';
const prefix = () => `/api/workspaces/${state.task.id}`;
const latest = () => state.task?.runs?.[0];
const isBusy = () => active.includes(latest()?.status);
const currentTaskId = () => Number(/^#(?:WK-|task-)?(\d+)$/i.exec(location.hash)?.[1] || 0);
const filepath = (path, preview=false) => `${prefix()}/file?path=${encodeURIComponent(path)}${preview ? '&preview=true' : ''}`;

async function api(url, options={}) {
  const init = {...options};
  if (init.body && !(init.body instanceof FormData)) {
    init.headers = {'Content-Type':'application/json', ...init.headers};
    init.body = JSON.stringify(init.body);
  }
  const response = await fetch(url, init);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : '请求失败，请重试。');
  }
  return response.json();
}
const post = (url, body) => api(url, {method:'POST',body});
let toast;
function notify(message) {
  byId('toast').textContent = message;
  byId('toast').hidden = false;
  clearTimeout(toast);
  toast = setTimeout(() => { byId('toast').hidden = true; }, 5800);
}

function show(content) {
  byId('dialog-content').innerHTML = content;
  if (!byId('dialog').open) byId('dialog').showModal();
}
const close = () => byId('dialog').close();
const closeButton = '<button type="button" data-action="close">关闭</button>';
const formActions = text => `<div class="actions">${closeButton}<button class="primary" type="submit">${esc(text)}</button></div>`;
const errorNode = '<p class="notice" id="form-error" hidden></p>';
function formError(error) {
  const node = byId('form-error');
  if (!node) return notify(error.message);
  node.textContent = error.message;
  node.hidden = false;
}
function openCreate() {
  show(`<h2>新建工作区</h2><form id="workspace-form">
    <label>任务名称<input name="title" maxlength="150" required placeholder="例如：本月项目交付复盘"></label>
    <label>工作目标<textarea name="brief" maxlength="12000" placeholder="可选，具体要求可在任务对话中补充"></textarea></label>
    ${errorNode}${formActions('创建工作区')}</form>`);
}
function openConnect() {
  show(`<h2>连接工作工具</h2><div class="fields">
    <p>Codex：${state.providers.codex ? '检测到本机 Codex' : '尚未检测到 Codex'}</p>
    <p>WorkBuddy：${state.providers.workbuddy ? '已配置 PC 本地助理' : '等待开放平台授权'}</p>
    <p class="subtle">在 WorkBuddy 开放平台添加以下回调地址，并启用本地助理的读取和调用权限。</p>
    <p class="paths">${esc(state.providers.callback)}</p></div>
    <form id="connect-form"><label>应用 Client ID<input name="client_id" required autocomplete="off"></label>
    <label>应用 Client Secret<input type="password" name="client_secret" required autocomplete="off"></label>
    ${errorNode}${formActions('前往 WorkBuddy 授权')}</form>`);
}

function drawList() {
  const needle = byId('search').value.toLocaleLowerCase();
  const matches = state.spaces.filter(item => (item.status === 'archived') === state.archive
      && `WK-${item.id} ${item.title} ${item.business_type}`.toLocaleLowerCase().includes(needle));
  byId('active-tab').setAttribute('aria-pressed', String(!state.archive));
  byId('archive-tab').setAttribute('aria-pressed', String(state.archive));
  byId('spaces').innerHTML = matches.map(item => `<button type="button" class="space" data-action="select" data-id="${item.id}" aria-current="${state.task?.id === item.id}">
    <strong>${esc(item.title)}</strong><small>WK-${item.id} · ${esc(item.business_type)}</small></button>`).join('')
      || `<p class="empty">${state.archive ? '暂无归档工作区' : '暂无进行中的工作区'}</p>`;
}
async function refreshList() {
  state.spaces = (await api('/api/workspaces')).workspaces;
  drawList();
}
function go(id) {
  state.archive = state.spaces.find(item => item.id === id)?.status === 'archived';
  if (location.hash === `#WK-${id}`) void select(id);
  else location.hash = `WK-${id}`;
}

function drawTask() {
  const task = state.task;
  if (!task) {
    byId('workspace').innerHTML = '<div class="blank"><h1>从一个工作区开始</h1><p class="subtle">上传材料，在网页选择 Codex 或 WorkBuddy 执行。</p><button type="button" class="primary" data-action="new">新建工作区</button></div>';
    drawList();
    return;
  }
  const archived = task.status === 'archived';
  const memories = task.suggestions?.memories || [];
  byId('workspace').innerHTML = `<div class="workhead">
    <div><h1>${esc(task.title)}</h1><div class="meta"><span class="badge">${task.work_id}</span>${esc(task.business_type)} · ${archived ? '已归档' : '工作区'}</div></div>
    <div class="actions">
      <button type="button" data-action="folder">打开目录</button>
      ${archived ? '<button type="button" data-action="resume-codex">在 Codex 中继续</button><button type="button" data-action="resume-workbuddy">在 WorkBuddy 中继续</button><button type="button" data-action="reopen" class="primary">重启工作区</button>'
        : `<button type="button" class="primary" data-action="finish" ${isBusy() ? 'disabled' : ''}>结束任务并归档</button>`}
    </div>
  </div>
  <div class="columns">
    <div class="stack">
      ${orbitDesk.renderProject(task)}
      <article class="card"><h2>工作对话</h2><div class="events" id="messages" role="log" aria-live="polite"></div>
      ${archived ? '' : `<form class="composer" id="send-form">
        <label class="sr-only" for="request">本轮工作要求</label><textarea id="request" required maxlength="15000" placeholder="输入本轮工作要求，或在同一工作区追加指示">${esc(state.request)}</textarea>
        <div class="actions"><div class="choices"><label class="sr-only" for="provider">执行工具</label><select id="provider" required>
          <option value="">选择执行工具</option><option value="codex" ${state.provider==='codex'?'selected':''}>Codex</option>
          <option value="workbuddy" ${state.provider==='workbuddy'?'selected':''}>WorkBuddy</option></select>
          <button type="button" data-action="prepare">拆解与复用</button></div>
          <button type="submit" id="send" class="primary">发送任务</button></div>
        <div id="composer-status" class="subtle"></div>
        <details class="plan" ${state.steps ? 'open' : ''}><summary>步骤与可复用经验</summary>
          <label class="sr-only" for="steps">每行一个工作步骤</label><textarea id="steps" placeholder="每行一个步骤，可修改">${esc(state.steps)}</textarea>
          <div class="checklist">${memories.map(item => `<label><input type="checkbox" name="memory" value="${item.id}" ${state.memories.has(item.id)?'checked':''}> ${esc(item.title)}</label>`).join('') || '<span class="subtle">同类任务的已审核经验会在这里出现。</span>'}</div>
        </details>
      </form>`}
      </article>
      <article class="card"><h2>当前工作文档</h2><div class="body">
        ${task.document?.markdown ? `<p class="subtle">${task.work_id} · v${task.document.revision} · ${esc(tools[task.document.updated_by] || task.document.updated_by)}</p><details><summary>查看内容</summary><pre>${esc(task.document.markdown)}</pre></details>` : '<p class="empty">执行成果回传后会显示在这里。</p>'}
        ${task.archive ? `<p class="subtle">最近归档 ${esc(when(task.archive.created_at))}</p>` : ''}
        ${task.memory_job ? `<p class="subtle">记忆 · ${esc(({queued:'排队中，等待本机模型',running:'提炼中',succeeded:'已提炼，可在知识与记忆中查看',failed:'提炼失败，可在原任务详情重试'})[task.memory_job.status] || task.memory_job.status)}</p>` : ''}
      </div></article>
    </div>
    <aside class="stack">
      <article class="card"><h2>流程视图</h2><div class="body" id="flow"></div></article>
      <article class="card"><h2>工作区文件</h2><div class="body">
        <div class="paths">${esc(task.directory)}</div>
        ${archived ? '' : `<div class="actions"><button type="button" data-action="pick-files" ${isBusy()?'disabled':''}>上传文件</button><button type="button" data-action="pick-folder" ${isBusy()?'disabled':''}>上传文件夹</button></div>
          <input id="files" type="file" multiple hidden><input id="folder" type="file" webkitdirectory multiple hidden>`}
        <div class="file-list">${(task.files || []).map(item => `<div class="file-line"><button type="button" data-action="preview" data-path="${esc(item.path)}">${esc(item.path)}</button><a href="${esc(filepath(item.path))}" download>下载</a></div>`).join('') || '<p class="empty">暂无工作区文件。</p>'}</div>
      </div></article>
    </aside>
  </div>`;
  drawProgress();
  drawList();
}

function drawProgress() {
  const task = state.task, run = latest();
  if (!task || !byId('messages')) return;
  const messages = [];
  const buffer = new Map();
  const alerts = new Map();
  let steps = run?.steps?.map(step => ({step,status:'pending'})) || [];
  for (const entry of task.events || []) {
    const body = entry.body;
    if (entry.kind === 'user') messages.push({name:'你 · '+tools[body.provider],text:body.text,user:true});
    if (entry.kind === 'delta' || entry.kind === 'reply') {
      const key = `${entry.run_id}:${body.item || 'assistant'}`;
      if (!buffer.has(key)) {
        const provider = task.runs.find(item => item.id === entry.run_id)?.provider;
        const value = {name:tools[provider] || '执行工具',text:''};
        buffer.set(key,value);
        messages.push(value);
      }
      const value = buffer.get(key);
      value.text = entry.kind === 'reply' ? body.text : value.text + body.text;
    }
    if (entry.run_id === run?.id) {
      if (entry.kind === 'plan') steps = body.steps || [];
      if (entry.kind === 'approval' || entry.kind === 'question') alerts.set(String(body.key), entry);
      if (entry.kind === 'resolved') alerts.delete(String(body.key));
    }
  }
  const feed = byId('messages');
  const follow = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 120;
  feed.innerHTML = messages.map(item => `<article class="message ${item.user?'user':''}"><strong>${esc(item.name)}</strong>${esc(item.text)}</article>`).join('')
    || '<p class="empty">在这里输入任务要求，选择执行工具后发送。</p>';
  if (follow) feed.scrollTop = feed.scrollHeight;
  const received = run && (task.events || []).some(entry => entry.run_id === run.id && ['files', 'reply'].includes(entry.kind));
  const current = task.status === 'archived' ? 4 : run?.status === 'succeeded' ? 3 : received && isBusy() ? 2 : run ? 1 : 0;
  const recent = (task.events || []).filter(entry => !['delta','reply','user','provider_turn','plan','buddy_checkpoint'].includes(entry.kind)).slice(-12).reverse();
  byId('flow').innerHTML = `<ol class="flow">${flow.map((item,index) =>
      `<li class="${index < current ? 'completed' : index === current ? 'current' : ''}"><i></i>${item}</li>`).join('')}</ol>
    ${run ? `<p class="meta"><span class="badge">${esc(labels[run.status] || run.status)}</span>${tools[run.provider]}</p>` : ''}
    ${run?.error ? `<p class="notice">${esc(run.error)}</p>` : ''}
    ${run?.status === 'uncertain' ? `<button type="button" data-action="resolve" data-id="${run.id}">我已核对执行端</button>` : ''}
    ${steps.length ? `<ol class="steps">${steps.map(step => `<li class="${esc(step.status)}">${esc(step.step)}</li>`).join('')}</ol>` : ''}
    ${recent.length ? `<div class="timeline">${recent.map(entry => `<div>${esc(when(entry.created_at))} · ${esc(entry.body.text || ({approval:'等待审批',question:'等待回答',linked:'已关联执行端',files:'文件已更新',resolved:'审批已处理'}[entry.kind] || entry.kind))}</div>`).join('')}</div>` : ''}`;
  if (run?.status === 'waiting') for (const entry of alerts.values()) {
    const body = entry.body;
    const controls = entry.kind === 'approval'
      ? (body.choices || []).map(decision => `<button data-action="approve" data-key="${esc(body.key)}" data-decision="${esc(decision)}">${({accept:'允许本次',decline:'拒绝',cancel:'取消'})[decision]}</button>`).join('')
      : `<button data-action="answer" data-key="${esc(body.key)}">回答问题</button>`;
    byId('flow').insertAdjacentHTML('beforeend', `<div class="notice"><p>${esc(body.reason || 'Codex 需要你补充信息。')}</p>
      ${body.command ? `<pre>${esc(body.command)}</pre>` : ''}${body.directory ? `<p>${esc(body.directory)}</p>` : ''}<div class="actions">${controls}</div></div>`);
  }
  if (byId('composer-status')) {
    byId('composer-status').textContent = state.issue || (state.sending ? '正在提交…' : isBusy() ? '当前轮次仍在处理。' : '');
    byId('send').disabled = state.sending || isBusy();
  }
  for (const action of ['finish','pick-folder','pick-files','orbit-project']) {
    const button = document.querySelector(`[data-action="${action}"]`);
    if (button) button.disabled = isBusy();
  }
}

async function select(id) {
  const serial = ++state.navigation;
  state.source?.close();
  clearTimeout(state.pendingReload);
  state.request = ''; state.steps = ''; state.memories.clear(); state.provider = ''; state.issue = ''; state.intent = null;
  if (!id) { state.task = null; drawTask(); return; }
  const entry = state.spaces.find(x => x.id === id);
  if (entry && !entry.managed) await post(`/api/workspaces/${id}/attach`);
  const current = await api(`/api/workspaces/${id}`);
  if (serial !== state.navigation) return;
  state.archive = current.status === 'archived';
  state.task = current;
  drawTask();
  const source = new EventSource(`/api/workspaces/${id}/events?after=${current.cursor}`);
  state.source = source;
  source.onmessage = message => {
    if (state.navigation !== serial) return;
    const entry = JSON.parse(message.data);
    if (entry.id <= state.task.cursor) return;
    state.task.cursor = entry.id;
    state.task.events.push(entry);
    const run = state.task.runs.find(item => item.id === entry.run_id);
    if (run && entry.kind === 'state') run.status = entry.body.status;
    if (['files','archive','reopen','linked','state','plan','reply','memory_used','project_context','inbox_linked'].includes(entry.kind) || !run && entry.kind === 'user') {
      clearTimeout(state.pendingReload);
      state.pendingReload = setTimeout(() => void reloadDetail().catch(error => notify(error.message)), 220);
    }
    drawProgress();
  };
}

async function reloadDetail() {
  if (!state.task || state.refreshing) return;
  const id = state.task.id;
  state.refreshing = true;
  try {
    const result = await api(`/api/workspaces/${id}`);
    if (state.task?.id !== id) return;
    const unseen = state.task.events.filter(entry => entry.id > result.cursor);
    result.events.push(...unseen);
    result.cursor = result.events.at(-1)?.id || 0;
    for (const entry of unseen) {
      const run = result.runs.find(item => item.id === entry.run_id);
      if (entry.kind === 'state' && run) run.status = entry.body.status;
    }
    const open = document.querySelector('.plan')?.open;
    const focus = document.activeElement?.id;
    const element = byId(focus);
    const location = element?.selectionStart;
    state.task = result;
    drawTask();
    if (open && document.querySelector('.plan')) document.querySelector('.plan').open = true;
    const replacement = byId(focus);
    if (replacement && focus && ['request','steps','provider'].includes(focus)) {
      replacement.focus({preventScroll:true});
      if (Number.isInteger(location) && replacement.setSelectionRange) replacement.setSelectionRange(location,location);
    }
  } finally { state.refreshing = false; }
}

async function upload(input) {
  if (!state.task || !input.files.length) return;
  const files = [...input.files];
  const url = prefix() + '/files';
  const body = new FormData();
  for (const file of files) {
    body.append('files',file);
    body.append('paths',file.webkitRelativePath || file.name);
  }
  notify(`正在上传 ${files.length} 份文件。`);
  const result = await post(url, body);
  notify(`已保存 ${result.saved.length} 份文件。`);
  await reloadDetail();
}

async function dispatch() {
  if (state.sending || isBusy() || !state.task) return;
  const form = byId('send-form');
  if (!form.reportValidity()) return;
  const request = state.request.trim();
  if (!request) return notify('请填写本轮工作要求。');
  const provider = state.provider;
  const id = state.task.id;
  if (provider === 'workbuddy' && !state.providers.workbuddy) return openConnect();
  const options = {provider,request,steps:state.steps.split('\n').map(s=>s.trim()).filter(Boolean).slice(0,12),memory_ids:[...state.memories].slice(0,3)};
  const signature = JSON.stringify(options);
  if (state.intent?.signature !== signature) state.intent = {signature,key:crypto.randomUUID()};
  state.sending = true;
  state.issue = '';
  drawProgress();
  try {
    await post(prefix() + '/runs', {...options,client_key:state.intent.key});
    if (state.task?.id === id) {
      state.request = ''; state.intent = null;
      await reloadDetail();
    }
  } catch(error) { if (state.task?.id === id) state.issue = error.message; }
  finally { state.sending = false; if (state.task?.id === id) drawProgress(); }
}

async function prepare() {
  if (!state.request.trim()) return notify('先输入要拆解的工作要求。');
  const id = state.task.id;
  notify('正在整理步骤和同类经验。');
  const result = await post(prefix() + '/prepare', {request:state.request.trim()});
  if (state.task?.id !== id) return;
  state.steps = result.steps.join('\n');
  state.task.suggestions.memories = result.memories;
  drawTask();
  notify(result.mode === 'local_model' ? '已生成可编辑的任务步骤。' : '已提供可编辑的基础步骤。');
}
async function reopen() {
  const result = await post(prefix()+'/reopen');
  state.archive = false;
  await refreshList();
  await reloadDetail();
  notify(`已打开原工作区 ${result.work_id}。`);
  return result;
}
async function nativeResume(provider) {
  const workspace = state.task;
  if (workspace.status === 'archived') await reopen();
  if (provider === 'codex') {
    const link = workspace.links?.codex;
    const uri = /^[a-z0-9_-]{6,128}$/i.test(link || '')
      ? `codex://threads/${link}`
      : `codex://threads/new?path=${encodeURIComponent(workspace.directory)}`;
    show(`<h2>继续 ${workspace.work_id}</h2><p class="paths">${esc(workspace.directory)}</p>
      <div class="actions">${closeButton}<a class="button" href="${esc(uri)}">打开 Codex</a></div>`);
  } else {
    show(`<h2>在 WorkBuddy 继续 ${workspace.work_id}</h2><p class="subtle">在 WorkBuddy 中选择这个工作区目录，再粘贴续做指令。</p>
      <pre>继续 ${workspace.work_id}。请使用 workbench-sync 同步。我已打开原工作区。</pre>
      <p class="paths">${esc(workspace.directory)}</p><div class="actions">${closeButton}
      <button type="button" data-action="folder">打开原目录</button><button type="button" data-action="copy">复制续做指令</button></div>`);
  }
}

async function action(button) {
  switch(button.dataset.action) {
    case 'new': return openCreate();
    case 'select': return go(Number(button.dataset.id));
    case 'close': return close();
    case 'folder': return post(prefix()+'/open-folder');
    case 'pick-files': return byId('files').click();
    case 'pick-folder': return byId('folder').click();
    case 'prepare': return prepare();
    case 'reopen': return reopen();
    case 'resume-codex': return nativeResume('codex');
    case 'resume-workbuddy': return nativeResume('workbuddy');
    case 'copy':
      await navigator.clipboard.writeText(`继续 ${state.task.work_id}。使用 workbench-sync 同步。原工作区：${state.task.directory}`);
      return notify('续做指令已复制。');
    case 'finish':
      return show(`<h2>结束工作区并归档</h2><p>保存 ${state.task.work_id} 的最新材料和工作文档，整理可审核的记忆。归档后仍可重启原工作区。</p><form id="finish-form">${errorNode}${formActions('确认归档')}</form>`);
    case 'resolve':
      return show(`<h2>核实执行端</h2><p>确认刚才的任务已经停止或从未启动后，再允许重新派单。</p><form id="resolve-form" data-id="${esc(button.dataset.id)}">${errorNode}${formActions('已核实，可重新派单')}</form>`);
    case 'preview': {
      const path = button.dataset.path;
      const file = await api(filepath(path,true)).catch(error => ({text:error.message}));
      return show(`<h2>${esc(path)}</h2><pre>${esc(file.text)}</pre><div class="actions">${closeButton}<a class="button" href="${esc(filepath(path))}" download>下载文件</a></div>`);
    }
    case 'approve': return post(`${prefix()}/runs/${latest().id}/review`,{key:button.dataset.key,decision:button.dataset.decision});
    case 'answer': {
      const current = latest();
      const question = (state.task.events || []).find(event => event.kind === 'question' && event.run_id === current.id && String(event.body.key) === button.dataset.key);
      return show(`<h2>回复 Codex</h2><form id="answer-form" data-key="${esc(button.dataset.key)}">
        ${(question?.body.questions || []).map(q => `<label>${esc(q.question || q.header)}<input name="${esc(q.id)}" required maxlength="3000" placeholder="${esc((q.options || []).map(o=>o.label).join(' / '))}"></label>`).join('')}
        ${errorNode}${formActions('发送回答')}</form>`);
    }
    default: return orbitDesk.action(button);
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-action]');
  if (button) void action(button).catch(error => notify(error.message));
});
document.addEventListener('input', event => {
  if (event.target.id === 'request') state.request = event.target.value;
  if (event.target.id === 'steps') state.steps = event.target.value;
});
document.addEventListener('change', event => {
  const element = event.target;
  if (element.id === 'provider') state.provider = element.value;
  if (element.name === 'memory') {
    if (element.checked) state.memories.add(Number(element.value)); else state.memories.delete(Number(element.value));
  }
  if (['files','folder'].includes(element.id)) void upload(element).catch(error => notify(error.message)).finally(() => {element.value = '';});
});
document.addEventListener('submit', event => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;
  event.preventDefault();
  if (form.id === 'send-form') { void dispatch().catch(formError); return; }
  const raw = Object.fromEntries(new FormData(form));
  const submit = form.querySelector('[type=submit]');
  if (submit) submit.disabled = true;
  void (async () => {
    if (form.id === 'workspace-form') {
      const created = await post('/api/workspaces', raw);
      close(); await refreshList(); go(created.id);
    } else if (form.id === 'connect-form') {
      const result = await post('/api/dispatch/workbuddy/connect',raw);
      location.assign(result.url);
    } else if (form.id === 'finish-form') {
      await post(prefix()+'/finish');
      close(); state.archive = true; await refreshList(); await reloadDetail();
      notify('工作区已归档。');
    } else if (form.id === 'resolve-form') {
      await post(`${prefix()}/runs/${form.dataset.id}/resolve-uncertain`);
      close(); await reloadDetail();
    } else if (form.id === 'answer-form') {
      await post(`${prefix()}/runs/${latest().id}/review`,{key:form.dataset.key,answers:raw});
      close();
    } else if (form.id.startsWith("orbit-")) {
      await orbitDesk.submit(form, raw);
    }
  })().catch(formError).finally(() => { if (submit?.isConnected) submit.disabled=false; });
});
byId('create').addEventListener('click',openCreate);
byId('connect').addEventListener('click',openConnect);
byId('search').addEventListener('input',drawList);
byId('active-tab').addEventListener('click',()=>{state.archive=false; drawList();});
byId('archive-tab').addEventListener('click',()=>{state.archive=true; drawList();});
window.addEventListener('hashchange',()=>void select(currentTaskId()).catch(error => notify(error.message)));
async function start() {
  await Promise.all([refreshList(),api('/api/dispatch/providers').then(providers=>{state.providers=providers;})]);
  await select(currentTaskId());
  if (new URLSearchParams(location.search).get('connected') === 'workbuddy') notify('WorkBuddy 已授权。');
  window.setInterval(()=>{
    if (document.visibilityState === 'visible') {
      void refreshList().catch(()=>{});
      void reloadDetail().catch(()=>{});
    }
  }, 10000);
}
void start().catch(error=>notify(error.message));
