'use strict';

// Directory requests do not hold a dialog or a server-side selection lock.
class LocalFileBrowser {
  constructor(dialog, browse, select) {
    this.dialog = dialog;
    this.browse = browse;
    this.select = select;
    this.current = null;
    this.request = null;
    this.session = 0;
    this.role = null;
    this.selected = null;
    this.query = selector => dialog.querySelector(selector);
    this.query('[data-picker-close]').onclick = () => this.close();
    this.query('[data-picker-cancel]').onclick = () => this.close();
    dialog.addEventListener('cancel', event => { event.preventDefault(); this.close(); });
    this.query('[data-picker-go]').onclick = () => this.load(this.query('#picker-directory').value);
    this.query('#picker-directory').onkeydown = event => {
      if (event.key === 'Enter') { event.preventDefault(); this.load(event.target.value); }
    };
    this.query('[data-picker-up]').onclick = () => this.load(this.current?.parent);
    this.query('#picker-filter').oninput = () => this.renderEntries();
    this.query('[data-picker-select]').onclick = () => {
      if (!this.selected) return;
      const path = this.selected;
      const role = this.role;
      this.close();
      this.select(role, path);
    };
  }

  cancelRequest() {
    this.session++;
    this.request?.abort();
    this.request = null;
  }

  close() {
    this.cancelRequest();
    this.selected = null;
    this.dialog.close();
  }

  open(role, sourcePath) {
    if (this.dialog.open) return;
    this.role = role;
    this.selected = null;
    this.query('#file-picker-title').textContent = role === 'pov' ? '选择第一视角录像' : '选择同场回放';
    this.query('#picker-filter').value = '';
    this.dialog.showModal();
    const parent = sourcePath ? sourcePath.slice(0, Math.max(sourcePath.lastIndexOf('/'), sourcePath.lastIndexOf('\\')) + 1) : null;
    this.load(parent || this.current?.path);
  }

  async load(path) {
    this.cancelRequest();
    const session = this.session;
    const controller = new AbortController();
    this.request = controller;
    this.selected = null;
    this.query('[data-picker-select]').disabled = true;
    this.query('#picker-selected').textContent = '选中录像后，点击“使用此录像”。';
    this.query('#picker-status').textContent = '正在读取文件夹…';
    this.query('#picker-status').classList.remove('error');
    this.query('#picker-list').setAttribute('aria-busy', 'true');
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 10000);
    try {
      const data = await this.browse(path, controller.signal);
      if (session !== this.session || !this.dialog.open || controller.signal.aborted) return;
      this.current = data;
      this.query('#picker-directory').value = data.path;
      this.query('#picker-filter').value = '';
      this.query('[data-picker-up]').disabled = !data.parent;
      const roots = this.query('#picker-roots');
      roots.replaceChildren();
      for (const root of data.roots) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = root.name;
        button.title = root.path;
        button.onclick = () => this.load(root.path);
        roots.append(button);
      }
      this.renderEntries();
      this.query('#picker-status').textContent = data.truncated
        ? '此文件夹项目较多，只显示前一部分。可直接填写更具体的文件夹路径。'
        : '只列出文件夹和视频文件，原录像留在原位置。';
    } catch (error) {
      if (session !== this.session || !this.dialog.open) return;
      this.query('#picker-status').textContent = timedOut
        ? '读取文件夹超时。可重试、选择其他文件夹，或取消后重新打开。'
        : error.message || '无法读取此文件夹，请选择其他位置。';
      this.query('#picker-status').classList.add('error');
    } finally {
      clearTimeout(timer);
      if (session === this.session) {
        this.request = null;
        this.query('#picker-list').setAttribute('aria-busy', 'false');
      }
    }
  }

  renderEntries() {
    const list = this.query('#picker-list');
    list.replaceChildren();
    const filter = this.query('#picker-filter').value.trim().toLocaleLowerCase();
    const entries = (this.current?.entries || []).filter(entry => entry.name.toLocaleLowerCase().includes(filter));
    for (const entry of entries) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'picker-entry';
      button.dataset.kind = entry.kind;
      button.setAttribute('aria-pressed', String(this.selected === entry.path));
      const kind = document.createElement('span');
      kind.className = 'picker-kind';
      kind.textContent = entry.kind === 'directory' ? '文件夹' : '录像';
      const name = document.createElement('span');
      name.className = 'picker-name';
      name.textContent = entry.name;
      const detail = document.createElement('span');
      detail.className = 'picker-size';
      detail.textContent = entry.kind === 'directory' ? '打开 →' : `${((entry.size_bytes || 0) / 1024 / 1024).toFixed(1)} MB`;
      button.append(kind, name, detail);
      button.onclick = () => {
        if (entry.kind === 'directory') return this.load(entry.path);
        this.selected = entry.path;
        this.query('#picker-selected').textContent = entry.name;
        this.query('[data-picker-select]').disabled = false;
        this.renderEntries();
      };
      list.append(button);
    }
    if (!entries.length) {
      const empty = document.createElement('p');
      empty.className = 'hint';
      empty.textContent = filter ? '没有匹配的文件夹或录像。' : '此文件夹中没有可选录像或子文件夹。';
      list.append(empty);
    }
  }
}
