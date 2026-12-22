'use strict';

/** Store just the directory handle, scoped to the local page path. */
async function directoryCache(handle) {
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open('paper-library-directories', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('folders');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = database.transaction('folders', handle ? 'readwrite' : 'readonly');
      const folders = tx.objectStore('folders');
      const key = location.pathname;
      const request = handle ? folders.put(handle, key) : folders.get(key);
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    database.close();
  }
}

function validWebLink(value) {
  if (!/^https?:\/\/[^\s/]+(?:\/\S*)?$/.test(value) || value.includes('\\')) {
    return false;
  }
  try {
    const url = new URL(value);
    return Boolean(url.hostname && !url.username && !url.password);
  } catch {
    return false;
  }
}

/** Edit the catalog embedded in this exact page. */
class StatusEditor {
  constructor(directory, jsonFile, htmlFile, jsonText, htmlText) {
    this.directory = directory;
    this.jsonFile = jsonFile;
    this.htmlFile = htmlFile;
    this.jsonText = jsonText;
    this.htmlText = htmlText;
  }

  static async read(handle) {
    return (await handle.getFile()).text();
  }

  static async checkConflicts(directory) {
    for await (const name of directory.keys()) {
      if (/^library[ ._(-].*\.json$/i.test(name) &&
          name.toLowerCase() !== 'library.json') {
        throw new Error('发现目录冲突副本，请先核对 ' + name);
      }
    }
  }

  static async connect(folder, page, saved = null, interactive = true) {
    const directory = saved || await window.showDirectoryPicker({
      id: 'paper-library', mode: 'readwrite',
    });
    if (saved) {
      const options = {mode: 'readwrite'};
      if (await saved.queryPermission(options) !== 'granted' &&
          (!interactive || await saved.requestPermission(options) !== 'granted')) {
        throw new DOMException('Permission denied', 'NotAllowedError');
      }
    }
    if (directory.name !== folder) {
      throw new Error('文件夹不匹配，请选择本页所在的 ' + folder + ' 文件夹。');
    }
    await StatusEditor.checkConflicts(directory);
    const jsonFile = await directory.getFileHandle('library.json');
    const htmlFile = await directory.getFileHandle('index.html');
    const jsonText = await StatusEditor.read(jsonFile);
    const htmlText = await StatusEditor.read(htmlFile);
    const {generated, ...catalog} = JSON.parse(page);
    catalog.notes = catalog.notes.map(({preview, ...note}) => note);
    if (catalog.schema_version !== 1 || !Number.isSafeInteger(catalog.revision) ||
        JSON.stringify(catalog) !== JSON.stringify(JSON.parse(jsonText)) ||
        !htmlText.includes(StatusEditor.dataBlock(page))) {
      throw new Error('目录与页面不一致。请确认文件夹并刷新页面，必要时运行 papers build。');
    }
    return new StatusEditor(directory, jsonFile, htmlFile, jsonText, htmlText);
  }

  static dataBlock(payload) {
    // Split the closing tag so the HTML parser never ends this script early.
    return '<script type="application/json" id="catalog">' + payload + '<\/script>';
  }

  async checkFiles() {
    await StatusEditor.checkConflicts(this.directory);
    if (await StatusEditor.read(this.jsonFile) !== this.jsonText ||
        await StatusEditor.read(this.htmlFile) !== this.htmlText) {
      throw new Error('文件已由其他程序修改，已停止写入。请刷新后重新授权。');
    }
  }

  async write(handle, text) {
    const stream = await handle.createWritable({mode: 'exclusive'});
    try {
      await stream.write(text);
      // Recheck after the permission prompt and immediately before replacement.
      await this.checkFiles();
      await stream.close();
    } catch (error) {
      await stream.abort().catch(() => {});
      throw error;
    }
  }

  async save(page, ids, status) {
    if (!Object.hasOwn(states, status)) throw new Error('无效的阅读状态。');
    const catalog = JSON.parse(this.jsonText);
    const next = JSON.parse(page);
    const changes = catalog.papers.filter(p => ids.has(p.id));
    if (changes.length !== ids.size || !Number.isSafeInteger(catalog.revision + 1)) {
      throw new Error('目录校验失败，请重新构建页面。');
    }
    const count = changes.filter(p => p.reading_status !== status).length;
    if (!count) return {count, page};
    for (const data of [catalog, next]) {
      for (const paper of data.papers) {
        if (ids.has(paper.id)) paper.reading_status = status;
      }
      data.revision++;
    }
    return this.commit(page, catalog, next, count);
  }

  async saveLinks(page, id, values) {
    const catalog = JSON.parse(this.jsonText);
    const next = JSON.parse(page);
    const current = catalog.papers.find(p => p.id === id);
    if (!current || !Number.isSafeInteger(catalog.revision + 1)) {
      throw new Error('请刷新页面后再试。');
    }
    const links = {...current.links};
    for (const key of ['paper', 'project']) {
      const url = values[key].trim();
      if (url && !validWebLink(url)) throw new Error('请填写有效的 HTTP 或 HTTPS 网址。');
      if (url) links[key] = url;
      else delete links[key];
    }
    if (JSON.stringify(links) === JSON.stringify(current.links || {})) {
      return {count: 0, page};
    }
    for (const data of [catalog, next]) {
      const paper = data.papers.find(p => p.id === id);
      if (Object.keys(links).length) paper.links = links;
      else delete paper.links;
      data.revision++;
    }
    return this.commit(page, catalog, next, 1);
  }

  async commit(page, catalog, next, count) {
    const json = JSON.stringify(catalog, null, 2) + '\n';
    const payload = JSON.stringify(next).replaceAll('<', '\\u003c');
    const block = StatusEditor.dataBlock(page);
    if (!this.htmlText.includes(block)) throw new Error('页面已变化，请刷新后重试。');
    const html = this.htmlText.replace(block, () => StatusEditor.dataBlock(payload));
    await this.checkFiles();
    await this.write(this.jsonFile, json);
    this.jsonText = json;
    try {
      await this.write(this.htmlFile, html);
      this.htmlText = html;
      await this.checkFiles();
    } catch {
      throw new Error('目录已提交，未能确认页面更新。请核对 library.json 并运行 papers build。');
    }
    return {count, page: payload};
  }
}
