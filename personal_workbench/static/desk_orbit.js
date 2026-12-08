const orbitDesk = (() => {
  const base = '/api/orbit';
  const link = (id, title) => '<button type="button" data-action="orbit-open" data-id="' + Number(id) + '">WK-' + Number(id) + ' · ' + esc(title) + '</button>';
  const memoryStatus = {approved:'可复用', pending:'待审核', dismissed:'已停用'};

  function renderProject(task) {
    const project = task.project || {};
    const knowledge = task.knowledge || {};
    const created = knowledge.created || [];
    const adopted = knowledge.adopted || [];
    const notes = project.inbox || [];
    return '<article class="card"><h2>任务背景与行动</h2><div class="body orbit-section">'
      + '<div><strong>背景</strong><p>' + esc(task.brief || '待补充背景') + '</p></div>'
      + '<div><strong>验收</strong><p>' + esc(project.acceptance || '待补充验收要求') + '</p></div>'
      + '<div><strong>行动</strong>' + (project.steps?.length
        ? '<ol>' + project.steps.map(step => '<li>' + esc(step) + '</li>').join('') + '</ol>'
        : '<p class="subtle">待补充行动步骤</p>') + '</div>'
      + (notes.length ? '<details><summary>收件箱来源（' + notes.length + '）</summary>'
        + notes.map(item => '<div><strong>' + esc(item.title) + '</strong><p>' + esc(item.body) + '</p></div>').join('') + '</details>' : '')
      + (task.status === 'active' ? '<div class="actions"><button type="button" data-action="orbit-project" '
        + (isBusy() ? 'disabled' : '') + '>编辑背景、验收和行动</button>'
        + (project.steps?.length ? '<button type="button" data-action="orbit-apply">用这些步骤派单</button>' : '') + '</div>' : '')
      + '</div></article><article class="card"><h2>经验关联</h2><div class="body orbit-section">'
      + (created.length ? '<div><strong>本任务提炼</strong><ul>' + created.map(item => '<li>' + esc(item.title)
        + ' · ' + esc(memoryStatus[item.status] || item.status) + '</li>').join('') + '</ul><a href="/#knowledge">打开知识与记忆</a></div>' : '')
      + (adopted.length ? '<div><strong>派单时引用</strong><ul>' + adopted.map(item => '<li>' + esc(item.title)
        + (item.source_task_id ? ' ' + link(item.source_task_id, item.source_title) : '') + '</li>').join('') + '</ul></div>' : '')
      + (!adopted.length && !created.length ? '<p class="empty">派单引用和归档提炼的经验会显示在这里。</p>' : '')
      + '</div></article>';
  }

  async function inbox(processed = false) {
    const {items} = await api(base + '/inbox?processed=' + processed);
    show('<h2>收件箱</h2><div class="actions"><button type="button" data-action="orbit-inbox" aria-pressed="' + !processed + '">待整理</button>'
      + '<button type="button" data-action="orbit-processed" aria-pressed="' + processed + '">已关联</button>'
      + '<button class="primary" type="button" data-action="orbit-capture">记录事项</button></div><div class="orbit-list">'
      + (items.map(item => '<article><strong>' + esc(item.title) + '</strong><p>' + esc(item.body) + '</p><small>' + esc(when(item.created_at))
        + '</small><div class="actions">' + (item.task_id ? link(item.task_id, item.task_title)
          : '<button type="button" data-action="orbit-edit" data-id="' + item.id + '">编辑</button>'
            + '<button type="button" data-action="orbit-convert" data-id="' + item.id + '">转为工作区</button>'
            + '<button type="button" data-action="orbit-link" data-id="' + item.id + '">关联已有工作区</button>') + '</div></article>').join('')
        || '<p class="empty">当前没有事项。</p>') + '</div><div class="actions">' + closeButton + '</div>');
    return items;
  }

  function capture(item) {
    const key = item ? '' : crypto.randomUUID();
    show('<h2>' + (item ? '编辑事项' : '记录事项') + '</h2><form id="orbit-capture" data-id="' + (item?.id || '') + '" data-key="' + key + '">'
      + '<label>标题<input name="title" maxlength="150" required value="' + esc(item?.title) + '"></label>'
      + '<label>内容<textarea name="body" maxlength="12000">' + esc(item?.body) + '</textarea></label>'
      + errorNode + formActions('保存事项') + '</form>');
  }

  async function journal(day = '') {
    const log = await api(base + '/journal' + (day ? '?day=' + encodeURIComponent(day) : ''));
    show('<h2>工作日志</h2><form id="orbit-journal" data-day="' + esc(log.day) + '">'
      + '<label>查看日期<input id="orbit-day" type="date" value="' + esc(log.day) + '"></label>'
      + '<label>当天重点<input name="focus" maxlength="1600" value="' + esc(log.focus) + '"></label>'
      + '<label>工作笔记<textarea name="notes" aria-label="工作笔记" maxlength="12000">' + esc(log.notes) + '</textarea></label>'
      + errorNode + formActions('保存日志') + '</form>'
      + '<div class="orbit-list"><div><h3>任务动态</h3>'
      + (log.activity.map(item => '<p>' + esc(when(item.created_at)) + ' · ' + esc(item.label) + ' ' + link(item.task_id, item.title) + '</p>').join('')
        || '<p class="empty">当天暂无任务动态。</p>') + '</div>'
      + '<div><h3>当天收件</h3>' + (log.inbox.map(item => '<p>' + esc(item.title) + ' ' + (item.task_id ? link(item.task_id, item.task_title) : '待整理') + '</p>').join('')
        || '<p class="empty">当天没有收件事项。</p>') + '</div>'
      + (log.day === log.today ? '<div><h3>进行中的工作</h3>'
        + (log.pending.map(item => '<p>' + link(item.id,item.title) + ' · ' + esc(labels[item.status] || '待派单') + '</p>').join('')
          || '<p class="empty">当前没有进行中的工作。</p>') + '</div>' : '') + '</div>');
  }

  function project() {
    const task = state.task;
    show('<h2>编辑背景、验收和行动</h2><form id="orbit-project" data-id="' + task.id + '">'
      + '<label>背景<textarea name="brief" aria-label="背景" maxlength="12000">' + esc(task.brief) + '</textarea></label>'
      + '<label>验收要求<textarea name="acceptance" aria-label="验收要求" maxlength="3000">' + esc(task.project?.acceptance) + '</textarea></label>'
      + '<label>行动步骤（每行一步）<textarea name="steps" aria-label="行动步骤（每行一步）">' + esc((task.project?.steps || []).join('\n')) + '</textarea></label>'
      + errorNode + formActions('保存') + '</form>');
  }

  async function openTask(taskId) {
    close();
    await refreshList();
    go(taskId);
  }

  async function action(button) {
    const id = Number(button.dataset.id);
    switch (button.dataset.action) {
      case 'orbit-inbox': return inbox();
      case 'orbit-processed': return inbox(true);
      case 'orbit-capture': return capture();
      case 'orbit-edit': {
        const {items} = await api(base + '/inbox');
        const item = items.find(entry => entry.id === id);
        if (!item) return inbox(true);
        return capture(item);
      }
      case 'orbit-convert':
        return show('<h2>转为工作区</h2><p>保留收件事项作为新 WK 的来源。</p><form id="orbit-convert" data-id="' + id + '">'
          + errorNode + formActions('创建工作区') + '</form>');
      case 'orbit-link': {
        await refreshList();
        const options = state.spaces.map(item => '<option value="' + item.id + '">WK-' + item.id + ' · ' + esc(item.title) + '</option>').join('');
        return show('<h2>关联已有工作区</h2><form id="orbit-convert" data-id="' + id + '"><label>工作区<select name="task_id" required>'
          + '<option value="">选择工作区</option>' + options + '</select></label>' + errorNode + formActions('确认关联') + '</form>');
      }
      case 'orbit-open': return openTask(id);
      case 'orbit-journal': return journal();
      case 'orbit-project': return project();
      case 'orbit-apply': {
        state.steps = state.task.project.steps.join('\n');
        drawTask();
        byId('steps').focus();
        return;
      }
    }
  }

  async function submit(form, raw) {
    switch (form.id) {
      case 'orbit-capture':
        if (form.dataset.id) await api(base + '/inbox/' + form.dataset.id, {method:'PATCH',body:raw});
        else await post(base + '/inbox', {...raw,client_key:form.dataset.key});
        return inbox();
      case 'orbit-convert': {
        const item = await post(base + '/inbox/' + form.dataset.id + '/convert', raw.task_id ? {task_id:Number(raw.task_id)} : {});
        return openTask(item.task_id);
      }
      case 'orbit-journal':
        await api(base + '/journal/' + form.dataset.day, {method:'PUT',body:raw});
        for (const field of form.elements) if (field.name) field.defaultValue = field.value;
        return notify('工作日志已保存。');
      case 'orbit-project': {
        const steps = raw.steps.split('\n').map(step => step.trim()).filter(Boolean);
        if (steps.length > 12) throw new Error('最多保存 12 个行动步骤。');
        await api(base + '/projects/' + form.dataset.id, {method:'PUT',body:{...raw,steps}});
        close();
        await reloadDetail();
      }
    }
  }

  document.addEventListener('change', event => {
    if (event.target.id !== 'orbit-day' || !event.target.value) return;
    const field = event.target;
    const form = field.form;
    const selected = field.value;
    if ([...form.elements].some(input => input.name && input.value !== input.defaultValue)
        && !window.confirm('切换日期会放弃这份日志尚未保存的修改。继续？')) {
      field.value = field.defaultValue;
      return;
    }
    void journal(selected).catch(formError);
  });
  return {renderProject, action, submit};
})();
