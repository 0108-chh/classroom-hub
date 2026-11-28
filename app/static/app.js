/* 文件摆渡 · 桌面端逻辑 */
(() => {
  'use strict';

  const BOOT = window.__FERRY_BOOT__ || {};
  const TOKEN = BOOT.token || '';
  const $ = (s, r = document) => r.querySelector(s);

  const state = {
    info: null,
    lastUrl: '',
    lastPair: '',
    uploading: false,
    pendingDelete: '',
  };

  const CHUNK = 4 * 1024 * 1024;

  /* ---------------- 请求 ---------------- */
  function api(path, opts = {}) {
    const url = path + (path.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(TOKEN);
    const init = { ...opts };
    if (opts.json !== undefined) {
      init.method = opts.method || 'POST';
      init.headers = { 'Content-Type': 'application/json' };
      init.body = JSON.stringify(opts.json);
    }
    return fetch(url, init).then((r) => r.json());
  }

  function toast(msg, ms = 2200) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('on');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove('on'), ms);
  }

  function copy(text, label) {
    const done = () => toast(label || '已复制');
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done).catch(() => fallback());
    } else fallback();

    function fallback() {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); done(); }
      catch (e) { toast('复制失败，请手动选择'); }
      ta.remove();
    }
  }

  /* ---------------- 小工具 ---------------- */
  function fmtSize(n) {
    if (!n && n !== 0) return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0; let v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i === 0 ? Math.round(v) : v.toFixed(v >= 100 ? 0 : 1)) + ' ' + u[i];
  }

  function fmtTime(ts) {
    if (!ts) return '—';
    const d = new Date(ts * 1000);
    const now = new Date();
    const same = d.toDateString() === now.toDateString();
    const p = (x) => String(x).padStart(2, '0');
    return same ? `${p(d.getHours())}:${p(d.getMinutes())}` : `${d.getMonth() + 1}/${d.getDate()}`;
  }

  function fmtClock(ts) {
    const d = new Date((ts || Date.now() / 1000) * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  function kindOf(name) {
    const ext = (name.split('.').pop() || '').toLowerCase();
    if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'heic', 'svg', 'ico'].includes(ext)) return ['img', ext.slice(0, 3)];
    if (['mp4', 'mov', 'mkv', 'avi', 'wmv', 'flv', 'webm', 'm4v'].includes(ext)) return ['vid', ext.slice(0, 3)];
    if (['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg', 'wma'].includes(ext)) return ['aud', ext.slice(0, 3)];
    if (['zip', 'rar', '7z', 'tar', 'gz', 'iso'].includes(ext)) return ['zip', ext.slice(0, 3)];
    if (['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'md', 'csv'].includes(ext)) return ['doc', ext.slice(0, 3)];
    if (['js', 'ts', 'py', 'java', 'json', 'html', 'css', 'c', 'cpp', 'go', 'rs', 'sh'].includes(ext)) return ['code', ext.slice(0, 3)];
    return ['', (ext || 'file').slice(0, 4)];
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  /* ---------------- 渲染 ---------------- */
  function renderChips(d) {
    const busChip = $('#chipBus');
    const dot = busChip.querySelector('.dot');
    const n = d.bus ? d.bus.online : 0;
    dot.className = 'dot ' + (n > 0 ? 'on' : (d.tunnel && d.tunnel.state === 'starting' ? 'wait' : 'err'));
    $('#busText').textContent = n > 0
      ? `信道正常 · ${n}/${(d.bus && d.bus.total) || 5}`
      : '信道未连上';

    const on = d.bus && d.bus.phone && d.bus.phone.on;
    const phoneChip = $('#chipPhone');
    phoneChip.querySelector('.dot').className = 'dot ' + (on ? 'on' : 'off');
    $('#phoneText').textContent = on
      ? '手机在线' + (d.bus.phone.name ? ' · ' + d.bus.phone.name : '')
      : '手机未连接';
  }

  function renderFiles(files) {
    const list = $('#fileList');
    const empty = $('#emptyState');
    if (!files || !files.length) {
      list.hidden = true;
      empty.hidden = false;
      list.innerHTML = '';
      return;
    }
    list.hidden = false;
    empty.hidden = true;

    const prev = new Set([...list.querySelectorAll('li')].map((li) => li.dataset.id));
    list.innerHTML = files.map((f) => {
      const [cls, label] = kindOf(f.name);
      const fresh = prev.size && !prev.has(f.id) ? ' fresh' : '';
      const confirming = state.pendingDelete === f.id;
      return `<li data-id="${esc(f.id)}">
        <span class="f-name">
          <i class="f-ico ${cls}">${esc(label)}</i>
          <span class="f-title${fresh}" title="${esc(f.name)}">${esc(f.name)}</span>
        </span>
        <span class="f-size">${fmtSize(f.size)}</span>
        <span class="f-src ${f.src === 'phone' ? 'phone' : 'desk'}">${f.src === 'phone' ? '手机' : '电脑'}</span>
        <span class="f-time">${fmtTime(f.ts)}</span>
        <span class="f-act">${confirming ? `
          <button class="icon-btn del" data-act="del-yes" title="确认删除">✓</button>
          <button class="icon-btn" data-act="del-no" title="取消">✕</button>` : `
          <button class="icon-btn" data-act="open" title="在文件夹中显示">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7h6l2 2h10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
          </button>
          <button class="icon-btn del" data-act="del" title="删除">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13"/></svg>
          </button>`}
        </span>
      </li>`;
    }).join('');
  }

  /* 正文里的链接就地变成可点的，其余保持纯文本 */
  const URL_RE = /https?:\/\/[^\s<>"'`）)】\]，。；！？、\u4e00-\u9fff]+/gi;

  function linkify(text) {
    const safe = esc(text || '');
    return safe.replace(URL_RE, (m) => {
      const u = m.replace(/[.,;:!?'"）)\]】>]+$/, '');
      const tail = m.slice(u.length);
      return `<a class="n-lnk" data-url="${esc(u)}" title="点击在电脑上打开">${esc(u)}</a>${tail}`;
    });
  }

  function renderNotes(notes) {
    const list = $('#noteList');
    const empty = $('#noteEmpty');
    if (!list || !empty) return;
    const arr = (notes || []).slice().reverse();
    if (!arr.length) {
      list.hidden = true;
      empty.hidden = false;
      list.innerHTML = '';
      return;
    }
    list.hidden = false;
    empty.hidden = true;
    list.innerHTML = arr.map((n) => {
      const urls = Array.isArray(n.urls) ? n.urls : [];
      const rows = urls.length >= 2
        ? `<div class="n-links">${urls.map((u, i) =>
            `<button class="n-link" data-url="${esc(u)}"><span class="n-i">${i + 1}</span><span class="n-u">${esc(u)}</span></button>`
          ).join('')}</div>`
        : '';
      return `<li class="n-item">
        <div class="n-meta"><span class="n-from">${esc(n.from || '手机')}</span><span class="n-time">${fmtClock(n.ts)}</span></div>
        <div class="n-text">${linkify(n.text)}</div>
        ${rows}
      </li>`;
    }).join('');
  }

  function renderBind(d) {
    const url = d.mobile_url || '';
    if (url !== state.lastUrl) {
      state.lastUrl = url;
      const img = $('#qrImg');
      img.style.opacity = '.25';
      img.onload = () => { img.style.opacity = '1'; };
      img.src = '/qr.png?size=420&v=' + Date.now();
      $('#qrStamp').textContent = '更新于 ' + fmtClock(Date.now() / 1000);
      $('#qrStamp').classList.add('flash');
      setTimeout(() => $('#qrStamp').classList.remove('flash'), 1400);
    }
    const addr = $('#addrText');
    addr.textContent = url.split('#')[0];
    addr.title = '点一下复制';
    $('#pairText').textContent = d.pairing || '';
    $('#deviceText').textContent = `设备 ${d.device_id} · 信道 ${(d.channel_id || '').slice(0, 8)}…`;
    $('#chanHint').textContent = d.channel === 'tunnel' ? '公网可达' : '同一 Wi-Fi';
    document.querySelector('.qr-scan').classList.toggle('show', !(d.bus && d.bus.phone && d.bus.phone.on));
  }

  function renderFoot(d) {
    document.querySelectorAll('#chanSeg button').forEach((b) => {
      b.classList.toggle('on', b.dataset.chan === d.channel);
    });
    const t = d.tunnel || {};
    let text = '直连模式';
    if (d.channel === 'tunnel') {
      if (t.state === 'on') text = '公网中转已连上';
      else if (t.state === 'downloading') text = '正在下载中转组件…';
      else if (t.state === 'starting') text = '正在连接公网…';
      else if (t.state === 'error') text = t.message || '公网连接失败';
      else text = '公网中转未开启';
    }
    $('#tunnelText').textContent = text;
    $('#boxText').textContent = d.box;
    $('#verText').textContent = 'v' + (d.version || '1.0.0');
    $('#appSub').textContent = d.bus && d.bus.phone && d.bus.phone.on
      ? '手机已连上，发便签、传文件都行'
      : '发便签、收文件，扫一次码就够';
  }

  async function poll() {
    try {
      const d = await api('/api/state');
      if (!d || !d.ok) return;
      const first = !state.info;
      state.info = d;
      renderChips(d);
      renderBind(d);
      renderFoot(d);
      const nkey = JSON.stringify((d.notes || []).map((n) => n.id));
      if (nkey !== poll._nkey) {
        poll._nkey = nkey;
        renderNotes(d.notes || []);
      }
      const key = JSON.stringify((d.files || []).map((f) => [f.id, f.size]));
      if (key !== poll._key) {
        poll._key = key;
        renderFiles(d.files || []);
      }
      if (first) document.body.classList.add('ready');
    } catch (e) { /* 服务重启中，下一轮再说 */ }
  }

  /* ---------------- 上传 ---------------- */
  /* 桌面窗口跑在 127.0.0.1（安全上下文），可以直接用 crypto.subtle */
  async function sha256hex(str) {
    const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(str));
    return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
  }

  function showProgress(name, pct) {
    $('#progressWrap').hidden = false;
    $('#pName').textContent = name;
    $('#pPct').textContent = Math.round(pct * 100) + '%';
    $('#pBar').style.width = (pct * 100).toFixed(1) + '%';
  }

  function hideProgress() {
    setTimeout(() => { $('#progressWrap').hidden = true; }, 900);
  }

  async function uploadOne(file, src, idx, total) {
    const size = file.size;
    const chunks = size ? Math.ceil(size / CHUNK) : 1;
    // 同名同大小同修改时间 = 同一个文件，重传能接上
    const id = await sha256hex(`${file.name}|${size}|${file.lastModified || 0}`).then((h) => h.slice(0, 20));
    const label = total > 1 ? `(${idx + 1}/${total}) ${file.name}` : file.name;

    let have = new Set();
    try {
      const st = await api(`/api/put/status?id=${id}`);
      if (st && st.ok && st.found && st.size === size) have = new Set(st.idx || []);
    } catch (e) { /* 当作新传 */ }

    const missing = [];
    for (let i = 0; i < chunks; i++) if (!have.has(i)) missing.push(i);

    let cursor = 0;
    let done = null;
    const errs = [];
    const lane = async () => {
      while (cursor < missing.length) {
        const i = missing[cursor++];
        const off = i * CHUNK;
        const end = Math.min(off + CHUNK, size);
        const r = await fetch(`/api/put?t=${encodeURIComponent(TOKEN)}&id=${id}` +
          `&name=${encodeURIComponent(file.name)}&size=${size}&off=${off}&idx=${i}&src=${src}`,
          { method: 'POST', body: file.slice(off, end) });
        const d = await r.json();
        if (!d || !d.ok) throw new Error((d && d.error) || '传输失败');
        have.add(i);
        showProgress(label, size ? Math.min(1, (have.size * CHUNK) / size) : 1);
        if (d.done) done = d;
      }
    };
    await Promise.all(Array.from({ length: Math.min(3, Math.max(1, missing.length)) },
      () => lane().catch((e) => errs.push(e))));
    if (errs.length) throw errs[0];
    return done;
  }

  async function uploadFiles(files, src = 'desk') {
    if (!files || !files.length) return;
    if (state.uploading) { toast('上一批还在传，稍等一下'); return; }
    state.uploading = true;
    const list = [...files];
    let ok = 0;
    try {
      for (let i = 0; i < list.length; i++) {
        try {
          await uploadOne(list[i], src, i, list.length);
          ok++;
        } catch (e) {
          toast(`「${list[i].name}」传输出错：${e.message}`, 3600);
          break;
        }
      }
    } finally {
      state.uploading = false;
      hideProgress();
      if (ok) toast(ok === 1 ? '已放入摆渡箱' : `${ok} 个文件已放入`);
      poll._key = '';
      poll();
    }
  }

  /* ---------------- 事件 ---------------- */
  function bindEvents() {
    $('#btnPick').addEventListener('click', () => $('#fileInput').click());

    // 便签：测试一条、把最近那条重新弹到屏幕上
    $('#btnTestNote').addEventListener('click', async () => {
      const d = await api('/api/note', {
        json: {
          text: '这是一条测试便签。\n手机发来的内容会以这样的便签纸弹在屏幕上。\nhttps://www.example.com',
          color: 'amber',
        },
      });
      if (!d.ok) toast('测试便签没发出去');
    });

    $('#btnShowNote').addEventListener('click', async () => {
      if (window.pywebview && window.pywebview.api) {
        await window.pywebview.api.show_note_window();
        return;
      }
      const d = await api('/api/note/nav', { json: { step: 0 } });
      if (!d.note || !d.note.id) toast('还没有便签');
    });

    $('#noteList').addEventListener('click', async (e) => {
      const el = e.target.closest('[data-url]');
      if (!el) return;
      const d = await api('/api/open-url', { json: { url: el.dataset.url } });
      toast(d.ok ? '已在浏览器中打开' : (d.error || '打不开这个链接'));
    });

    $('#fileInput').addEventListener('change', (e) => {
      uploadFiles(e.target.files);
      e.target.value = '';
    });

    $('#btnFolder').addEventListener('click', async () => {
      const d = await api('/api/open', { json: {} });
      if (!d.ok) toast(d.error || '打不开');
    });

    $('#btnChangeBox').addEventListener('click', async () => {
      const d = await api('/api/pick-box', { json: {} });
      if (d.ok) { toast('存放位置已更换'); poll._key = ''; poll(); }
      else if (!d.cancelled) toast(d.error || '没换成');
    });

    $('#btnCopyAddr').addEventListener('click', () => copy($('#addrText').textContent, '地址已复制'));
    $('#addrText').addEventListener('click', (e) => {
      e.preventDefault();
      copy($('#addrText').textContent, '地址已复制');
    });
    $('#btnCopyPair').addEventListener('click', () => copy($('#pairText').textContent, '配对码已复制'));

    $('#chanSeg').addEventListener('click', async (e) => {
      const b = e.target.closest('button');
      if (!b || b.classList.contains('on')) return;
      b.parentElement.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
      const d = await api('/api/settings', { json: { channel: b.dataset.chan } });
      if (d && d.ok) {
        state.lastUrl = '';
        toast(b.dataset.chan === 'tunnel' ? '正在建立公网通道…' : '已切回局域网直连');
        poll();
      }
    });

    $('#fileList').addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-act]');
      if (!btn) return;
      const li = btn.closest('li');
      const id = li.dataset.id;
      const act = btn.dataset.act;
      if (act === 'open') {
        const d = await api('/api/open', { json: { id } });
        if (!d.ok) toast(d.error || '打不开');
      } else if (act === 'del') {
        state.pendingDelete = id;
        renderFiles(state.info.files || []);
        setTimeout(() => {
          if (state.pendingDelete === id) { state.pendingDelete = ''; renderFiles(state.info.files || []); }
        }, 4000);
      } else if (act === 'del-yes') {
        state.pendingDelete = '';
        const d = await api('/api/delete', { json: { id } });
        toast(d.ok ? '已删除' : (d.error || '删除失败'));
        poll._key = ''; poll();
      } else if (act === 'del-no') {
        state.pendingDelete = '';
        renderFiles(state.info.files || []);
      }
    });

    // 拖拽放入
    let dragDepth = 0;
    const veil = $('#dropVeil');
    window.addEventListener('dragenter', (e) => {
      if (!e.dataTransfer || ![...e.dataTransfer.types].includes('Files')) return;
      dragDepth++;
      veil.classList.add('on');
    });
    window.addEventListener('dragover', (e) => { e.preventDefault(); });
    window.addEventListener('dragleave', () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) veil.classList.remove('on');
    });
    window.addEventListener('drop', (e) => {
      e.preventDefault();
      dragDepth = 0;
      veil.classList.remove('on');
      if (e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
    });

    // 快捷键
    window.addEventListener('keydown', (e) => {
      if (e.key === 'F5') { e.preventDefault(); poll._key = ''; poll(); }
    });
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    bindEvents();
    poll();
    setInterval(poll, 1500);
    // 绑定面板的时间戳自己走，避免页面看着像卡住
    setInterval(() => {
      if (state.info) renderChips(state.info);
    }, 5000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
