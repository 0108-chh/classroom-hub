/* 课堂摆渡 · 手机网页版
 *
 * 四件事：
 *  1) 扫码拿到「设备号 + 密钥」，据此算出只有这两台机器知道的信道（不经过任何服务器登记）
 *  2) 连公共 MQTT 节点，在信道上收电脑广播的当前地址 —— 地址怎么变都能自己找回来
 *  3) 拿到地址后走 HTTP 分片上传/下载，文件不经过 MQTT
 *  4) 便签走同一个地址的 HTTP 接口，电脑立刻弹置顶便签纸；链接会变成可点的
 *
 * 配对信息存在 localStorage，只要不点「重绑」，下次打开直接就是已绑定状态。
 */
(() => {
  'use strict';

  const $ = (s) => document.querySelector(s);
  const TOKEN_KEY = 'ff.token';
  const PAIR_KEY = 'ff.pair';
  const BASE_KEY = 'ff.base';
  const CHUNK = 4 * 1024 * 1024;

  /* ================= SHA-256（http 页面没有 crypto.subtle，自己实现） ================= */
  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);

  function sha256hex(str) {
    const bytes = new TextEncoder().encode(str);
    const bitLen = bytes.length * 8;
    const withPad = new Uint8Array((((bytes.length + 9) >> 6) + 1) << 6);
    withPad.set(bytes);
    withPad[bytes.length] = 0x80;
    const dv = new DataView(withPad.buffer);
    dv.setUint32(withPad.length - 4, bitLen >>> 0, false);
    dv.setUint32(withPad.length - 8, Math.floor(bitLen / 4294967296), false);

    let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
    let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
    const w = new Uint32Array(64);

    for (let off = 0; off < withPad.length; off += 64) {
      for (let i = 0; i < 16; i++) w[i] = dv.getUint32(off + i * 4, false);
      for (let i = 16; i < 64; i++) {
        const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
        const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
      for (let i = 0; i < 64; i++) {
        const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        const ch = (e & f) ^ (~e & g);
        const t1 = (h + S1 + ch + K[i] + w[i]) >>> 0;
        const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        const maj = (a & b) ^ (a & c) ^ (b & c);
        const t2 = (S0 + maj) >>> 0;
        h = g; g = f; f = e; e = (d + t1) >>> 0;
        d = c; c = b; b = a; a = (t1 + t2) >>> 0;
      }
      h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
      h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
    }
    return [h0, h1, h2, h3, h4, h5, h6, h7]
      .map((x) => x.toString(16).padStart(8, '0')).join('');
  }
  function rotr(x, n) { return ((x >>> n) | (x << (32 - n))) >>> 0; }

  /* ================= 配对 ================= */
  // CB1 是本应用的配对串；FF1 是上一代「文件摆渡」的，认它只为让老绑定不用重扫
  const PAIR_PREFIXES = ['CB1', 'FF1'];

  function parsePair(text) {
    const parts = (text || '').trim().split('|');
    if (parts.length < 3 || !PAIR_PREFIXES.includes(parts[0])) return null;
    const dev = parts[1].toUpperCase();
    const key = parts[2].toUpperCase();
    if (dev.length < 4 || key.length < 6) return null;
    let name = '';
    if (parts[3]) {
      try {
        let b = parts[3].toUpperCase().replace(/-/g, '+').replace(/_/g, '/');
        while (b.length % 8) b += '=';
        name = decodeURIComponent(escape(atob(b)));
      } catch (e) { name = ''; }
    }
    return { dev, key, name, channel: sha256hex(dev + ':' + key).slice(0, 20) };
  }

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || '',
    pair: null,
    base: localStorage.getItem(BASE_KEY) || '',
    hub: null,
    baseKind: '',
    connected: false,
    uploading: false,
    clients: [],
    publishTimer: 0,
  };

  const isTunnel = () => /trycloudflare/.test(state.base || '');

  /* 公网隧道单连接很慢，分片小一点、并发多一点；局域网就大步走 */
  const chunkSize = () => (isTunnel() ? 1024 * 1024 : 4 * 1024 * 1024);
  const laneCount = () => (isTunnel() ? 6 : 4);

  async function postChunk(url, body, tries = 3) {
    let lastErr;
    for (let t = 0; t < tries; t++) {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 45000);
      try {
        const r = await fetch(url, { method: 'POST', body, signal: ctrl.signal });
        clearTimeout(timer);
        return await r.json();
      } catch (e) {
        clearTimeout(timer);
        lastErr = e;
        await new Promise((res) => setTimeout(res, 700 * (t + 1)));
      }
    }
    throw lastErr || new Error('网络不稳定');
  }

  function toast(msg, ms = 2400) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('on');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove('on'), ms);
  }

  /* ================= 地址解析 ================= */
  function withToken(u) {
    const sep = u.includes('?') ? '&' : '?';
    return u + sep + 't=' + encodeURIComponent(state.token);
  }

  async function ping(url, timeout = 2200) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), timeout);
      const r = await fetch(url.replace(/\/+$/, '') + '/api/ping', {
        cache: 'no-store', signal: ctrl.signal,
      });
      clearTimeout(timer);
      if (!r.ok) return null;
      const d = await r.json();
      return d && d.ok ? d : null;
    } catch (e) { return null; }
  }

  async function resolveBase() {
    const cands = [];
    const push = (url, kind) => {
      if (!url || cands.some((c) => c.url === url)) return;
      cands.push({ url: url.replace(/\/+$/, ''), kind });
    };
    if (state.hub) {
      push(state.hub.lan, 'lan');
      push(state.hub.tunnel, 'tunnel');
    }
    push(state.base, 'last');
    if (location.protocol.startsWith('http')) push(location.origin, 'same');

    if (!cands.length) return null;
    const results = await Promise.all(cands.map((c) => ping(c.url)));
    for (let i = 0; i < cands.length; i++) {
      if (results[i]) {
        const changed = cands[i].url !== state.base;
        state.base = cands[i].url;
        // 只有两种传输：隧道域名走公网，其余都是局域网直连
        state.baseKind = /trycloudflare|\.trycloudflare\.com/.test(state.base) ? 'tunnel' : 'lan';
        localStorage.setItem(BASE_KEY, state.base);
        if (changed) renderChan();
        return results[i];
      }
    }
    return null;
  }

  function renderChan() {
    const map = { lan: '同一 Wi-Fi 直连', tunnel: '公网中转', last: '上次的地址', same: '当前地址' };
    $('#chanText').textContent = '连接方式：' + (state.base ? (map[state.baseKind] || '已连接') : '未连接');
    $('#verText').textContent = 'v' + (state.hub && state.hub.app ? state.hub.app : '1.0.0');
  }

  /* ================= MQTT 信道 ================= */
  const BROKERS = [
    'wss://broker-cn.emqx.io:8084/mqtt',
    'wss://broker.emqx.io:8084/mqtt',
    'wss://broker.hivemq.com:8884/mqtt',
    'wss://test.mosquitto.org:8081',
  ];

  function stopMqtt() {
    (state.clients || []).forEach((c) => { try { c.end(true); } catch (e) {} });
    state.clients = [];
    clearInterval(state.publishTimer);
  }

  function startMqtt() {
    stopMqtt();
    if (!state.pair || typeof mqtt === 'undefined') return;
    const base = 'ff1/' + state.pair.channel;
    const ph = JSON.stringify({ on: true, name: '手机', ts: Math.floor(Date.now() / 1000) });

    BROKERS.forEach((url) => {
      let c;
      try {
        c = mqtt.connect(url, {
          clientId: 'ffm-' + Math.random().toString(16).slice(2, 10),
          keepalive: 45,
          reconnectPeriod: 4000,
          connectTimeout: 9000,
          clean: true,
          will: { topic: base + '/ph', payload: ph, qos: 1, retain: true },
        });
      } catch (e) { return; }

      c.on('connect', () => {
        state.connected = true;
        renderDot();
        c.subscribe(base + '/hub', { qos: 1 });
        c.subscribe(base + '/st', { qos: 1 });
        c.publish(base + '/hello', '1', { qos: 1 });
        c.publish(base + '/ph', ph, { qos: 1, retain: true });
      });
      c.on('close', () => {
        state.connected = state.clients.some((x) => x && x.connected);
        renderDot();
      });
      c.on('error', () => {});
      c.on('message', (topic, payload) => {
        let d;
        try { d = JSON.parse(payload.toString()); } catch (e) { return; }
        if (topic.endsWith('/hub') && d && d.t === 'hub') {
          state.hub = d;
          if (d.name) {
            $('#devName').textContent = d.name;
            document.title = '课堂摆渡 · ' + d.name;
          }
          // 电脑每次广播都重新核对一次：可能刚换了地址，也可能刚从公网切回局域网
          resolveBase().then((ok) => { if (ok) { renderChan(); renderDot(); refreshList(); } });
        } else if (topic.endsWith('/st') && d && d.t === 'st') {
          renderDot(d.on);
        }
      });
      state.clients.push(c);
    });

    state.publishTimer = setInterval(() => {
      state.clients.forEach((c) => {
        if (c && c.connected) {
          try { c.publish(base + '/ph', ph, { qos: 1, retain: true }); } catch (e) {}
          try { c.publish(base + '/hello', '1', { qos: 1 }); } catch (e) {}
        }
      });
    }, 40000);
  }

  function renderDot(deskOnline) {
    const dot = $('#devDot');
    const on = state.connected && deskOnline !== false;
    dot.className = 'dot ' + (on ? 'on' : (state.connected ? 'wait' : 'err'));
    $('#devSub').textContent = on
      ? (state.baseKind === 'lan' ? '已绑定 · 同一 Wi-Fi' : '已绑定 · 公网可达')
      : (state.connected ? '信道正常，等电脑上线' : '正在连接信道…');
  }

  /* ================= 文件列表 ================= */
  function fmtSize(n) {
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0; let v = n || 0;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i === 0 ? Math.round(v) : v.toFixed(v >= 100 ? 0 : 1)) + ' ' + u[i];
  }

  function kindOf(name) {
    const ext = (name.split('.').pop() || '').toLowerCase();
    if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'heic', 'svg'].includes(ext)) return ['img', ext.slice(0, 3)];
    if (['mp4', 'mov', 'mkv', 'avi', 'wmv', 'webm'].includes(ext)) return ['vid', ext.slice(0, 3)];
    if (['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg'].includes(ext)) return ['aud', ext.slice(0, 3)];
    if (['zip', 'rar', '7z', 'tar', 'gz', 'iso'].includes(ext)) return ['zip', ext.slice(0, 3)];
    if (['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'md', 'csv'].includes(ext)) return ['doc', ext.slice(0, 3)];
    if (['js', 'py', 'json', 'html', 'css', 'java', 'c', 'go'].includes(ext)) return ['code', ext.slice(0, 3)];
    return ['', (ext || 'file').slice(0, 4)];
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  async function refreshList() {
    if (!state.base) { $('#fileList').innerHTML = '<li class="placeholder">还没连上电脑</li>'; return; }
    try {
      const r = await fetch(withToken(state.base + '/api/m/list'), { cache: 'no-store' });
      const d = await r.json();
      if (!d.ok) return;
      if (d.name) {
        $('#devName').textContent = d.name;
        document.title = '课堂摆渡 · ' + d.name;
      }
      const files = d.files || [];
      const ul = $('#fileList');
      $('#listTip').hidden = files.length > 0;
      if (!files.length) {
        ul.innerHTML = '<li class="placeholder">电脑上还没有文件</li>';
        return;
      }
      ul.innerHTML = files.map((f) => {
        const [cls, label] = kindOf(f.name);
        return `<li>
          <i class="f-ico ${cls}">${esc(label)}</i>
          <div class="f-main">
            <div class="f-name" title="${esc(f.name)}">${esc(f.name)}</div>
            <div class="f-sub">${fmtSize(f.size)} · ${f.src === 'phone' ? '手机传来' : '电脑放的'}</div>
          </div>
          <button class="dl" data-id="${esc(f.id)}" data-size="${f.size}" data-name="${esc(f.name)}">下载</button>
        </li>`;
      }).join('');
    } catch (e) { /* 下一轮 */ }
  }

  /* ================= 下载（同样开多连接） ================= */
  async function downloadFile(fid, size, name, btn) {
    if (!state.base) return toast('还没连上电脑');
    const href = withToken(state.base + '/api/m/get?id=' + encodeURIComponent(fid));
    const old = btn.textContent;

    // 超大文件不在内存里拼（手机扛不住），交给浏览器自己下
    if (!size || size > 120 * 1024 * 1024 || !window.fetch || !window.ReadableStream) {
      window.location.href = href;
      return;
    }

    const lanes = Math.min(4, Math.max(1, Math.ceil(size / (6 * 1024 * 1024))));
    const part = Math.ceil(size / lanes);
    let got = 0;
    btn.disabled = true;
    btn.textContent = '0%';

    try {
      const bufs = await Promise.all(Array.from({ length: lanes }, async (_, i) => {
        const a = i * part;
        const b = Math.min(a + part - 1, size - 1);
        if (a > b) return new Uint8Array(0);
        const r = await fetch(href, { headers: { Range: `bytes=${a}-${b}` }, cache: 'no-store' });
        if (r.status !== 206) throw new Error('服务器不支持分片下载');
        const total = b - a + 1;
        const out = new Uint8Array(total);
        const reader = r.body.getReader();
        let off = 0;
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          if (off + value.length > total) break;
          out.set(value, off);
          off += value.length;
          got += value.length;
          btn.textContent = Math.min(99, Math.round((got / size) * 100)) + '%';
        }
        return out;
      }));
      const blob = new Blob(bufs, { type: 'application/octet-stream' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      btn.textContent = '已保存';
      setTimeout(() => { btn.textContent = old; btn.disabled = false; }, 2200);
    } catch (e) {
      // 分片下载失败就退回普通链接，至少能下
      btn.disabled = false;
      btn.textContent = old;
      window.location.href = href;
    }
  }

  /* ================= 上传 ================= */
  function randId() {
    const a = new Uint8Array(10);
    (crypto.getRandomValues ? crypto : { getRandomValues: (x) => x.map(() => Math.random() * 256) }).getRandomValues(a);
    return [...a].map((b) => Math.round(b).toString(16).padStart(2, '0')).join('');
  }

  function queueItem(name) {
    const li = document.createElement('li');
    li.className = 'q-item';
    li.innerHTML = `<div class="q-top"><span class="q-name">${esc(name)}</span>
      <span class="q-pct">0%</span></div>
      <div class="q-bar"><i></i></div>
      <div class="q-meta"><span class="q-state">准备中</span><span class="q-size"></span></div>`;
    $('#queueList').appendChild(li);
    $('#queue').hidden = false;
    return li;
  }

  async function uploadOne(file) {
    const li = queueItem(file.name);
    const bar = li.querySelector('.q-bar i');
    const pct = li.querySelector('.q-pct');
    const stEl = li.querySelector('.q-state');
    li.querySelector('.q-size').textContent = fmtSize(file.size);

    const size = file.size;
    const chunk = chunkSize();
    const total = size ? Math.ceil(size / chunk) : 1;
    // 文件名 + 大小 + 修改时间 决定 id：同一个文件重传能接上，不同文件不会串
    const id = sha256hex(file.name + '|' + size + '|' + (file.lastModified || 0)).slice(0, 20);

    const setP = (p) => {
      const v = Math.max(0, Math.min(1, p));
      bar.style.width = (v * 100).toFixed(1) + '%';
      pct.textContent = Math.round(v * 100) + '%';
    };

    if (!state.base) {
      const ok = await resolveBase();
      if (!ok) {
        li.classList.add('fail');
        stEl.textContent = '连不上电脑';
        throw new Error('连不上电脑');
      }
    }

    stEl.textContent = '准备中';
    let have = new Set();
    try {
      const sr = await fetch(withToken(state.base + '/api/put/status?id=' + id), { cache: 'no-store' });
      const sd = await sr.json();
      if (sd && sd.found && sd.size === size) have = new Set(sd.idx || []);
    } catch (e) { /* 当作新传 */ }

    const missing = [];
    for (let i = 0; i < total; i++) if (!have.has(i)) missing.push(i);
    if (have.size) {
      stEl.textContent = `接着上次继续（已有 ${have.size}/${total} 片）`;
      setP(Math.min(1, (have.size * chunk) / (size || 1)));
    } else {
      stEl.textContent = '传输中';
    }

    let cursor = 0;
    let result = null;
    const errs = [];
    const lane = async () => {
      while (cursor < missing.length) {
        const i = missing[cursor++];
        const off = i * chunk;
        const end = Math.min(off + chunk, size);
        const url = withToken(state.base + '/api/put') +
          `&id=${id}&name=${encodeURIComponent(file.name)}&size=${size}` +
          `&off=${off}&idx=${i}&cs=${chunk}&src=phone`;
        const d = await postChunk(url, file.slice(off, end));
        if (!d || !d.ok) throw new Error((d && d.error) || '传输失败');
        have.add(i);
        setP(size ? Math.min(1, (have.size * chunk) / size) : 1);
        if (d.done) result = d;
      }
    };

    await Promise.all(Array.from({ length: Math.min(laneCount(), Math.max(1, missing.length)) },
      () => lane().catch((e) => { errs.push(e); })));
    if (errs.length) throw errs[0];

    if (!result && missing.length === 0) {
      try {
        const r = await fetch(withToken(state.base + '/api/put/finish?id=' + id), { method: 'POST' });
        const d = await r.json();
        if (d && d.ok) result = d;
      } catch (e) { /* 忽略 */ }
    }

    li.classList.add('done');
    stEl.textContent = '已送达';
    pct.textContent = '完成';
    bar.style.width = '100%';
    return true;
  }

  async function uploadFiles(files) {
    if (!files || !files.length) return;
    if (state.uploading) { toast('上一批还在传，稍等一下'); return; }
    state.uploading = true;
    let ok = 0;
    const total = files.length;
    for (let i = 0; i < total; i++) {
      $('#queueNote').textContent = total > 1 ? `${i + 1} / ${total}` : '';
      try {
        await uploadOne(files[i]);
        ok++;
      } catch (e) {
        const items = $('#queueList').children;
        const last = items[items.length - 1];
        if (last && !last.classList.contains('done')) {
          last.classList.add('fail');
          last.querySelector('.q-state').textContent = e.message || '失败';
        }
        toast(`「${files[i].name}」失败：${e.message}`, 3400);
        break;
      }
    }
    state.uploading = false;
    if (ok) toast(ok === 1 ? '已送到电脑' : `${ok} 个文件已送到电脑`);
    setTimeout(() => { $('#queue').hidden = true; $('#queueList').innerHTML = ''; $('#queueNote').textContent = ''; }, 4200);
    refreshList();
    // 顺便让电脑端立刻刷新列表
    try { await fetch(withToken(state.base + '/api/m/ph'), { method: 'POST', body: JSON.stringify({ on: true, name: '手机', ts: Math.floor(Date.now() / 1000) }) }); } catch (e) {}
  }

  /* ================= 绑定 ================= */
  function showBind(err) {
    $('#bindCard').hidden = false;
    $('#bindErr').textContent = err || '';
  }

  function applyPair(text) {
    const p = parsePair(text);
    if (!p) { showBind('配对码格式不对，应该是 CB1|…… 这样的'); return false; }
    state.pair = p;
    localStorage.setItem(PAIR_KEY, text.trim());
    $('#bindCard').hidden = true;
    $('#pairInput').value = '';
    if (p.name) $('#devName').textContent = p.name;
    startMqtt();
    resolveBase().then((ok) => {
      if (ok) { refreshList(); toast('已绑定 ' + (p.name || '这台电脑')); }
      else setTimeout(() => resolveBase().then((k) => k && refreshList()), 2500);
    });
    return true;
  }

  /* ================= 便签 ================= */
  const NOTE_COLORS = [
    { k: 'amber', v: '#FFF6CF' },
    { k: 'rose', v: '#FFE6EC' },
    { k: 'sky', v: '#E2EEFF' },
    { k: 'green', v: '#DFF6E6' },
    { k: 'violet', v: '#ECE4FF' },
  ];
  const QUICK_PHRASES = [
    '请翻到第 12 页',
    '安静一下，看这里',
    '这道题再听一遍',
    '课间休息，可以离开座位',
  ];
  let noteColor = localStorage.getItem('cb.color') || 'amber';

  function buildColors() {
    const box = $('#noteColors');
    if (!box) return;
    box.textContent = '';
    NOTE_COLORS.forEach((c) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'c-dot' + (c.k === noteColor ? ' on' : '');
      b.style.background = c.v;
      b.dataset.k = c.k;
      b.setAttribute('aria-label', c.k);
      b.addEventListener('click', () => {
        noteColor = c.k;
        localStorage.setItem('cb.color', c.k);
        buildColors();
      });
      box.appendChild(b);
    });
  }

  function buildQuick() {
    const box = $('#noteQuick');
    if (!box) return;
    box.textContent = '';
    QUICK_PHRASES.forEach((p) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'q-chip';
      b.textContent = p;
      b.addEventListener('click', () => {
        const ta = $('#noteInput');
        const cur = ta.value.trim();
        ta.value = cur ? cur + '\n' + p : p;
        ta.focus();
      });
      box.appendChild(b);
    });
  }

  async function sendNote() {
    const ta = $('#noteInput');
    const text = (ta.value || '').trim();
    if (!text) { toast('先写点内容'); return; }
    if (!state.base) {
      const ok = await resolveBase();
      if (!ok) { toast('还没连上电脑，稍等一下再试'); return; }
    }
    const btn = $('#btnSendNote');
    btn.disabled = true;
    try {
      const r = await fetch(withToken(state.base + '/api/m/note'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, color: noteColor, from: '手机网页版' }),
      });
      const d = await r.json();
      if (!d || !d.ok) { toast((d && d.error) || '发送失败'); return; }
      ta.value = '';
      toast(d.urls && d.urls.length
        ? '已发送，电脑上可以点开链接'
        : '已发送，电脑上应该弹出来了');
    } catch (e) {
      toast('发送失败：' + e.message);
    } finally {
      btn.disabled = false;
    }
  }

  function switchTab(name) {
    const want = name === 'file' ? 'file' : 'note';
    document.querySelectorAll('#tabs .tab').forEach((b) => {
      b.classList.toggle('on', b.dataset.tab === want);
    });
    const pn = $('#paneNote');
    const pf = $('#paneFile');
    if (pn) pn.hidden = want !== 'note';
    if (pf) pf.hidden = want !== 'file';
    localStorage.setItem('cb.tab', want);
    if (want === 'file' && state.base) refreshList();
  }

  /* ================= 启动 ================= */
  function boot() {
    const url = new URL(location.href);
    const tk = url.searchParams.get('t');
    if (tk) {
      state.token = tk;
      localStorage.setItem(TOKEN_KEY, tk);
    }
    const hashPair = decodeURIComponent((location.hash || '').slice(1));
    let saved = localStorage.getItem(PAIR_KEY) || '';

    // 扫码进来的配对码优先（可能是重新绑定到另一台电脑）
    if (hashPair && parsePair(hashPair)) {
      saved = hashPair;
      localStorage.setItem(PAIR_KEY, hashPair);
      history.replaceState(null, '', url.pathname + (tk ? '?t=' + encodeURIComponent(tk) : ''));
    }

    if (saved && parsePair(saved)) {
      state.pair = parsePair(saved);
    } else {
      showBind('');
    }

    if ($('#devName')) $('#devName').textContent = state.pair && state.pair.name ? state.pair.name : '课堂摆渡';
    renderChan();
    renderDot();

    $('#btnPick').addEventListener('click', () => $('#fileInput').click());
    $('#fileInput').addEventListener('change', (e) => {
      const files = [...e.target.files];
      e.target.value = '';
      uploadFiles(files);
    });
    $('#btnRefresh').addEventListener('click', () => {
      resolveBase().then(() => refreshList());
    });
    $('#fileList').addEventListener('click', (e) => {
      const btn = e.target.closest('.dl');
      if (!btn) return;
      downloadFile(btn.dataset.id, Number(btn.dataset.size), btn.dataset.name, btn);
    });
    $('#btnRebind').addEventListener('click', () => {
      stopMqtt();
      state.pair = null;
      localStorage.removeItem(PAIR_KEY);
      showBind('');
    });
    $('#btnSavePair').addEventListener('click', () => applyPair($('#pairInput').value));

    // 便签页
    buildColors();
    buildQuick();
    document.querySelectorAll('#tabs .tab').forEach((b) => {
      b.addEventListener('click', () => switchTab(b.dataset.tab));
    });
    $('#btnSendNote').addEventListener('click', sendNote);
    $('#noteInput').addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') sendNote();
    });
    switchTab(localStorage.getItem('cb.tab') || 'note');

    if (state.pair) {
      startMqtt();
      resolveBase().then((ok) => {
        if (ok) refreshList();
        else setTimeout(() => resolveBase().then((k) => k && refreshList()), 2000);
      });
    }

    setInterval(() => {
      if (document.hidden) return;
      if (!state.base) { resolveBase().then((ok) => ok && refreshList()); }
    }, 6000);

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) {
        resolveBase().then((ok) => ok && refreshList());
      }
    });

    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
