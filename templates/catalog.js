'use strict';
const $ = id => document.getElementById(id);
const db = JSON.parse($('catalog').textContent);
const states = {unknown:'状态未知', unread:'未读', reading:'在读', skimmed:'略读', read:'已读'};
const kinds = {experiment:'实验方案', reading:'阅读笔记', survey:'综述笔记', other:'其他笔记'};
const languages = {en:'英文', zh:'中文', bilingual:'双语', other:'其他语言', unknown:'未知语言'};
const roles = {original:'原文', translation:'译文', annotated:'批注版', unknown:'角色未知'};
const pubs = {conference:'主会', workshop:'Workshop', journal:'期刊', preprint:'预印本', report:'报告'};
const fields = ['分类','标签','阅读状态','发表年份','发表场所','中文 PDF','笔记类型'];
const active = fields.map(() => new Set());
const selected = new Set();
let editor = null;
let busy = false;
let visible = [];
const rows = db.papers.map(p => {
  const notes = db.notes.filter(n => n.paper_ids.includes(p.id));
  const pub = p.publication;
  const facets = [
    [db.collections[p.collection].replace('_',' ')], p.tags, [states[p.reading_status]],
    [String(pub?.year || '年份未知')], [pub?.venue || '未登记'],
    [p.files.some(f => ['zh','bilingual'].includes(f.language)) ? '有中文 PDF' : '无中文 PDF'],
    notes.length ? [...new Set(notes.map(n => kinds[n.kind]))] : ['无笔记']
  ];
  const text = [p.title,p.id,...(p.aliases || []),...(p.authors || []),...p.tags,
                p.summary_zh,p.doi,p.arxiv,pub?.venue,pub?.year].join(' ').toLowerCase();
  return {p, notes, facets, text};
});
function el(tag, parent, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  parent.append(node);
  return node;
}
function link(parent, label, href, cls) {
  const a = el('a', parent, label, cls);
  a.href = href;
  if (!href.startsWith('#')) {
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  }
  return a;
}
function local(path) {
  return './' + path.split('/').map(encodeURIComponent).join('/');
}
function copyPath(parent, path, label = '复制路径') {
  const btn = el('button', parent, label, 'copy');
  btn.onclick = async () => {
    try {
      await navigator.clipboard.writeText(path);
      btn.textContent = '已复制';
      setTimeout(() => btn.textContent = label, 1400);
    } catch {
      window.prompt(label, path);
    }
  };
}
function drawFilters() {
  const open = new Set([...$('filters').querySelectorAll('details[open]')]
      .map(box => box.firstChild.textContent));
  const firstDraw = !$('filters').childElementCount;
  $('filters').replaceChildren();
  fields.forEach((field, i) => {
    const counts = new Map();
    for (const row of rows) {
      for (const key of row.facets[i]) counts.set(key, (counts.get(key) || 0) + 1);
    }
    for (const key of active[i]) {
      if (!counts.has(key)) counts.set(key, 0);
    }
    if (!counts.size) return;
    const box = el('details', $('filters'));
    box.open = firstDraw ? window.innerWidth > 850 && [0,1,2,6].includes(i) :
        open.has(field);
    el('summary', box, field);
    for (const key of [...counts.keys()].sort()) {
      const label = el('label', box);
      const input = el('input', label);
      input.type = 'checkbox';
      input.value = key;
      input.checked = active[i].has(key);
      input.dataset.field = i;
      input.onchange = () => {
        if (input.checked) active[i].add(key);
        else active[i].delete(key);
        render();
      };
      el('span', label, key);
      el('span', label, counts.get(key), 'count');
    }
  });
}
function metadata(parent, row) {
  const p = row.p;
  const bar = el('div', parent, null, 'meta');
  if (editor && parent.tagName === 'ARTICLE') {
    const box = el('input', bar, null, 'pick');
    box.type = 'checkbox';
    box.checked = selected.has(p.id);
    box.setAttribute('aria-label', '选择 ' + p.title);
    box.onchange = () => {
      if (box.checked) selected.add(p.id);
      else selected.delete(p.id);
      updateBatch();
    };
  }
  if (p.publication) el('span', bar, p.publication.venue + ' ' + p.publication.year, 'venue');
  el('span', bar, row.facets[0][0]);
  const badge = el('span', bar, null, 'status ' + p.reading_status);
  if (editor) {
    const picker = el('select', badge);
    picker.setAttribute('aria-label', '阅读状态 · ' + p.title);
    addOptions(picker);
    picker.value = p.reading_status;
    picker.disabled = busy;
    picker.onchange = () => {
      const value = picker.value;
      picker.value = p.reading_status;
      saveStatus(new Set([p.id]), value);
    };
  } else {
    badge.textContent = states[p.reading_status];
    badge.title = '点击上方“启用标注”后可修改';
  }
}
function render() {
  const terms = $('q').value.trim().toLowerCase().split(/\s+/);
  const found = rows.filter(r => terms.every(t => r.text.includes(t)) &&
    active.every((set, i) => !set.size || r.facets[i].some(value => set.has(value))));
  if ($('sort').value === 'year') {
    found.sort((a,b) => (b.p.publication?.year || 0) - (a.p.publication?.year || 0));
  } else if ($('sort').value === 'title') {
    found.sort((a,b) => a.p.title.localeCompare(b.p.title));
  }
  $('count').textContent = found.length + ' / ' + rows.length + ' 篇';
  $('empty').hidden = found.length !== 0;
  $('chips').replaceChildren();
  for (const input of $('filters').querySelectorAll('input:checked')) {
    el('button', $('chips'), input.value + '  ×').onclick = () => input.click();
  }
  const list = document.createDocumentFragment();
  for (const row of found) {
    const p = row.p;
    const article = el('article', list);
    metadata(article, row);
    const hash = '#paper=' + p.id;
    link(el('h2', article), p.title, hash);
    if (p.summary_zh) el('p', article, p.summary_zh);
    const actions = el('div', article, null, 'actions');
    p.files.forEach((f, i) => {
      const label = languages[f.language] + ' PDF' + (f.version ? ' · ' + f.version :
        p.files.filter(other => other.language === f.language).length > 1 ? ' ' + (i + 1) : '');
      link(actions, label, local(f.path), 'file');
    });
    if (row.notes.length) link(actions, row.notes.length + ' 份笔记', hash, 'noteLink');
    link(actions, '查看详情 →', hash, 'more');
  }
  $('results').replaceChildren(list);
  visible = found.map(row => row.p.id);
  const shown = new Set(visible);
  for (const id of selected) {
    if (!shown.has(id)) selected.delete(id);
  }
  updateBatch();
}
function localPath(relative) {
  const path = decodeURIComponent(new URL(relative, location.href).pathname);
  return /^\/[a-z]:\//i.test(path) ? path.slice(1).replaceAll('/', '\\') : path;
}

function drawSources(parent, paper) {
  parent.replaceChildren();
  el('h3', parent, '论文与项目');
  const labels = {paper: '论文原文', project: '项目主页或代码仓库'};
  const links = paper.links || {};
  const fallback = paper.doi ? 'https://doi.org/' + encodeURI(paper.doi) :
      paper.arxiv ? 'https://arxiv.org/abs/' + encodeURI(paper.arxiv) : '';
  for (const [key, label] of Object.entries(labels)) {
    const line = el('div', parent, null, 'sourceLine');
    el('span', line, label);
    const url = links[key] || (key === 'paper' && fallback);
    if (url && validWebLink(url)) {
      link(line, url, url);
      copyPath(line, url, '复制网址');
    } else {
      el('span', line, '未填写');
    }
  }
  if (!editor) {
    if (typeof window.showDirectoryPicker !== 'function' ||
        location.protocol !== 'file:') {
      el('p', parent, '当前只读。请在桌面版 Chrome 或 Edge 中打开本地 index.html。');
      return;
    }
    const panel = el('div', parent, null, 'panel');
    el('strong', panel, '当前只读');
    el('span', panel, '允许编辑此文件夹后，即可修改网址和阅读状态。');
    el('p', panel, localPath('./'), 'path');
    copyPath(panel, localPath('./'));
    if (remembered) {
      const reuse = el('button', panel, '继续使用当前库', 'primary');
      reuse.onclick = () => connectDirectory(remembered);
    }
    const choose = el('button', panel, remembered ? '重新选择文件夹' :
        '选择文件夹并授权编辑', 'primary');
    choose.id = 'detailChoose';
    choose.onclick = () => connectDirectory(null);
    return;
  }
  const form = el('form', parent, null, 'linkEditor');
  for (const [key, label] of Object.entries(labels)) {
    const field = el('label', form, label);
    const input = el('input', field);
    input.name = key;
    input.type = 'url';
    input.placeholder = key === 'paper' ? '论文集、DOI 或 arXiv 网址' :
        '项目主页或 GitHub 仓库网址';
    input.value = links[key] || '';
  }
  el('button', form, '保存网址', 'primary');
  const message = el('span', form);
  form.onsubmit = async event => {
    event.preventDefault();
    if (!editor || busy) return;
    const values = Object.fromEntries(new FormData(form));
    if (Object.values(values).some(v => v.trim() && !validWebLink(v.trim()))) {
      message.textContent = '请输入完整的 HTTP 或 HTTPS 网址。';
      return;
    }
    setBusy(true);
    message.textContent = '正在保存…';
    try {
      const result = await editor.saveLinks($('catalog').textContent, paper.id, values);
      $('catalog').textContent = result.page;
      const updated = JSON.parse(result.page);
      db.revision = updated.revision;
      paper.links = updated.papers.find(p => p.id === paper.id).links;
      updateStamp();
      drawSources(parent, paper);
      notifyUser(result.count ? '网址已保存。' : '网址没有变化。');
    } catch (error) {
      editor = null;
      refreshControls();
      notifyUser(describeError(error), true);
    } finally {
      setBusy(false);
    }
  };
}

function drawEvidence(parent, text) {
  const paragraph = el('p', parent);
  const urls = new Set();
  let offset = 0;
  for (const match of text.matchAll(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g)) {
    if (!validWebLink(match[2])) continue;
    paragraph.append(text.slice(offset, match.index));
    link(paragraph, match[1] + ' ↗', match[2]);
    urls.add(match[2]);
    offset = match.index + match[0].length;
  }
  paragraph.append(text.slice(offset));
  return urls;
}

function showPaper() {
  const row = rows.find(r => location.hash === '#paper=' + r.p.id);
  const dialog = $('reader');
  if (!row) {
    dialog.close();
    return;
  }
  const p = row.p;
  $('detailFeedback').textContent = '';
  $('identifier').textContent = p.id;
  const detail = $('detail');
  detail.replaceChildren();
  metadata(detail, row);
  el('h2', detail, p.title).id = 'paperTitle';
  if (p.authors) el('p', detail, p.authors.join(' · '), 'intro');
  if (p.aliases) el('p', detail, p.aliases.join(' / '), 'intro');
  if (p.summary_zh) el('p', detail, p.summary_zh, 'intro');
  const tags = el('div', detail, null, 'flex');
  for (const tag of p.tags) el('span', tags, tag, 'tag');
  drawSources(el('div', detail, null, 'sources'), p);
  el('h3', detail, '本地 PDF');
  for (const f of p.files) {
    const group = el('div', detail, null, 'actions');
    link(group, [languages[f.language],roles[f.role],f.version].filter(Boolean).join(' · '), local(f.path), 'file');
    const path = localPath(local(f.path));
    copyPath(group, path);
    el('p', detail, path, 'path');
  }
  let evidenceUrls = new Set();
  if (p.publication) {
    el('h3', detail, '发表依据 · ' + pubs[p.publication.kind]);
    evidenceUrls = drawEvidence(detail, p.publication.evidence);
  }
  const refs = el('div', detail, null, 'actions');
  if (p.doi) link(refs, 'DOI ' + p.doi, 'https://doi.org/' + encodeURI(p.doi));
  if (p.arxiv) link(refs, 'arXiv ' + p.arxiv, 'https://arxiv.org/abs/' + encodeURI(p.arxiv));
  for (const [name, url] of Object.entries(p.links || {})) {
    if (name === 'paper' || name === 'project' || evidenceUrls.has(url)) continue;
    if (/^https?:\/\//.test(url)) link(refs, name + ' ↗', url);
  }
  if (row.notes.length) el('h3', detail, '关联笔记');
  for (const note of row.notes) {
    const box = el('details', detail);
    el('summary', box, kinds[note.kind] + ' · ' + note.path.split('/').pop());
    const controls = el('div', box, null, 'actions');
    link(controls, '打开原文件', local(note.path), 'file');
    copyPath(controls, note.path);
    if (note.preview == null) el('p', box, '未生成预览，请确认文件在本地可读后重新构建。');
    else {
      box.ontoggle = () => {
        if (box.open && !box.querySelector('.preview')) {
          // Only the HTML-disabled Markdown renderer supplies this fragment.
          el('div', box, null, 'preview').innerHTML = note.preview;
        }
      };
    }
  }
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
function reset() {
  $('q').value = '';
  for (const set of active) set.clear();
  for (const input of $('filters').querySelectorAll('input')) input.checked = false;
  render();
}
function updateStamp() {
  $('stamp').textContent = '修订 ' + db.revision + '　·　' + db.notes.length + ' 份笔记';
  el('div', $('stamp'), '构建于 ' + db.generated.slice(0,16).replace('T',' '));
}

function addOptions(select) {
  for (const [key, label] of Object.entries(states)) {
    select.add(new Option(label, key));
  }
}

function updateBatch() {
  $('batch').hidden = !editor;
  $('all').checked = visible.length > 0 && selected.size === visible.length;
  $('all').indeterminate = selected.size > 0 && selected.size < visible.length;
  $('selected').textContent = '已选 ' + selected.size + ' 篇';
  $('applyStatus').disabled = busy || !selected.size || !$('bulkStatus').value;
  $('all').disabled = busy || !visible.length;
  $('bulkStatus').disabled = busy;
}

function notifyUser(message, error = false) {
  for (const id of ['feedback', 'detailFeedback']) {
    $(id).textContent = message;
    $(id).classList.toggle('error', error);
  }
}

function setBusy(value) {
  busy = value;
  for (const control of document.querySelectorAll(
      '#connect, #choose, #reuse, #cancel, .sources .panel button, .status select, .pick, .linkEditor input, .linkEditor button')) {
    control.disabled = busy;
  }
  updateBatch();
}

function refreshControls() {
  $('connect').textContent = editor ? '退出标注' : '启用标注';
  $('connect').classList.toggle('connected', Boolean(editor));
  $('permission').hidden = true;
  $('connect').setAttribute('aria-expanded', 'false');
  selected.clear();
  $('bulkStatus').value = '';
  render();
  const detail = $('detail');
  if ($('reader').open) {
    const row = rows.find(r => r.p.id === $('identifier').textContent);
    if (row) {
      detail.querySelector('.meta').remove();
      metadata(detail, row);
      detail.prepend(detail.lastChild);
      const sources = detail.querySelector('.sources');
      if (Boolean(editor) !== Boolean(sources.querySelector('form'))) {
        drawSources(sources, row.p);
      }
    }
  }
}

function describeError(error) {
  if (error.name === 'AbortError') return '操作已取消。';
  if (error.name === 'NotFoundError') return '请选择含有 library.json 和 index.html 的论文库文件夹。';
  if (['NotAllowedError', 'SecurityError'].includes(error.name)) {
    return '未获得读写权限，请在桌面版 Chrome 或 Edge 中打开本地页面并授权。';
  }
  return error.message;
}

async function saveStatus(ids, status) {
  if (busy || !editor || !ids.size) return;
  setBusy(true);
  notifyUser('正在保存…');
  try {
    const result = await editor.save($('catalog').textContent, ids, status);
    $('catalog').textContent = result.page;
    db.revision = JSON.parse(result.page).revision;
    for (const row of rows) {
      if (ids.has(row.p.id)) {
        row.p.reading_status = status;
        row.facets[2] = [states[status]];
      }
    }
    drawFilters();
    updateStamp();
    notifyUser(result.count ?
        '已将 ' + result.count + ' 篇标为“' + states[status] + '”，已保存到本地。' :
        '所选论文已是该状态，无需保存。');
  } catch (error) {
    editor = null;
    notifyUser(describeError(error), true);
  } finally {
    setBusy(false);
    refreshControls();
  }
}

const folder = decodeURIComponent(location.pathname.split('/').at(-2) || '');
$('folder').textContent = localPath('./');
copyPath($('folder').parentElement, localPath('./'));
let remembered = null;
function rememberDirectory(handle) {
  remembered = handle;
  $('reuse').hidden = !handle;
  $('choose').textContent = handle ? '重新选择文件夹' : '选择论文库文件夹';
}
const welcome = $('welcome');
const preferenceKey = 'paper-library-mode:' + location.pathname;
function saveMode(mode) {
  try {
    localStorage.setItem(preferenceKey, mode);
  } catch {
    // Browsing remains available when local preferences are disabled.
  }
}

function browseOnly() {
  if (busy) return;
  saveMode('read');
  $('autoEdit').checked = false;
  $('permission').insertBefore($('autoEdit').parentElement, $('reuse'));
  welcome.close();
}

$('welcomePath').textContent = localPath('./');
copyPath($('locationBox'), localPath('./'));
$('browseOnly').onclick = browseOnly;
welcome.oncancel = event => {
  event.preventDefault();
  browseOnly();
};
$('startEditing').onclick = () => connectDirectory(null);

async function initializeAccess() {
  if (location.protocol !== 'file:' || !window.showDirectoryPicker) {
    notifyUser('只读浏览。编辑请使用桌面版 Chrome 或 Edge 打开本地 index.html。');
    return;
  }
  let mode = null;
  try {
    mode = localStorage.getItem(preferenceKey);
  } catch {
    // Show the guide if the browser cannot remember the choice.
  }
  $('autoEdit').checked = !mode || mode === 'auto';
  if (!mode) welcome.showModal();
  else $('permission').insertBefore($('autoEdit').parentElement, $('reuse'));
  const handle = await directoryCache().catch(() => null);
  if (busy || editor || handle?.name !== folder || handle.kind !== 'directory') return;
  rememberDirectory(handle);
  if (mode !== 'auto' || !$('permission').hidden) return;
  if (await handle.queryPermission({mode: 'readwrite'}).catch(() => 'denied') === 'granted') {
    if (!busy && !editor) await connectDirectory(handle, false);
  } else {
    notifyUser('当前只读。点击“启用标注”并选择“继续使用当前库”可重新授权。');
  }
}
$('connect').onclick = () => {
  if (editor) {
    editor = null;
    saveMode('read');
    refreshControls();
    notifyUser('已退出标注。');
  } else if (typeof window.showDirectoryPicker !== 'function' ||
             location.protocol !== 'file:') {
    notifyUser('当前为只读模式。请用桌面版 Chrome 或 Edge 直接打开本地 index.html。', true);
  } else {
    notifyUser('');
    $('permission').hidden = !$('permission').hidden;
    $('connect').textContent = $('permission').hidden ? '启用标注' : '取消授权流程';
    $('connect').setAttribute('aria-expanded', String(!$('permission').hidden));
  }
};
$('cancel').onclick = () => {
  refreshControls();
  notifyUser('');
};
async function connectDirectory(saved, interactive = true) {
  if (busy) return;
  setBusy(true);
  $('startEditing').disabled = $('browseOnly').disabled = true;
  $('welcomeError').textContent = '';
  try {
    editor = await StatusEditor.connect(folder, $('catalog').textContent, saved, interactive);
    saveMode($('autoEdit').checked ? 'auto' : 'manual');
    welcome.close();
    $('permission').insertBefore($('autoEdit').parentElement, $('reuse'));
    if (editor.directory.kind === 'directory') {
      rememberDirectory(editor.directory);
      directoryCache(editor.directory).catch(() => {});
    }
    refreshControls();
    notifyUser('可单篇或批量标注阅读状态。点击论文标题可编辑原文和项目网址。');
  } catch (error) {
    $('welcomeError').textContent = describeError(error);
    notifyUser(describeError(error), error.name !== 'AbortError');
  } finally {
    $('startEditing').disabled = $('browseOnly').disabled = false;
    setBusy(false);
  }
}
$('choose').onclick = () => connectDirectory(null);
$('reuse').onclick = () => connectDirectory(remembered);
addOptions($('bulkStatus'));
$('bulkStatus').onchange = updateBatch;
$('all').onchange = () => {
  selected.clear();
  if ($('all').checked) {
    for (const id of visible) selected.add(id);
  }
  render();
};
$('applyStatus').onclick = () => {
  const status = $('bulkStatus').value;
  if (selected.size > 1 && !window.confirm(
      '将所选 ' + selected.size + ' 篇论文标为“' + states[status] + '”？')) return;
  saveStatus(new Set(selected), status);
};
window.addEventListener('beforeunload', event => {
  if (busy && editor) {
    event.preventDefault();
    event.returnValue = true;
  }
});
$('reset').onclick = $('again').onclick = reset;
updateStamp();
$('sort').onchange = $('q').oninput = render;
$('close').onclick = () => $('reader').close();
$('reader').onclose = () => {
  if (location.hash.startsWith('#paper=')) history.replaceState(null,'',location.href.split('#')[0]);
};
window.addEventListener('hashchange', showPaper);
document.addEventListener('keydown', event => {
  if (event.key === '/' && document.activeElement !== $('q') && !$('reader').open) {
    event.preventDefault();
    $('q').focus();
  }
});
drawFilters();
render();
showPaper();
initializeAccess();
