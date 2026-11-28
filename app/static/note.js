'use strict';

const $ = (s) => document.querySelector(s);
window.__alive = true;

const TOKEN = new URL(location.href).searchParams.get('t') || '';

/* 原生桥：只有窗口尺寸、拖动、隐藏这几件事真的需要它 */
async function call(name, ...args) {
  if (!window.pywebview || !window.pywebview.api) return null;
  try { return await window.pywebview.api[name](...args); } catch (e) { return null; }
}

/* 数据接口：便签页是从本机服务加载的，同源，所以直接走 HTTP 最稳 */
async function api(path, body) {
  const sep = path.includes('?') ? '&' : '?';
  const init = { cache: 'no-store' };
  if (body !== undefined) {
    init.method = 'POST';
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(body);
  }
  try {
    const r = await fetch(path + sep + 't=' + encodeURIComponent(TOKEN), init);
    return await r.json();
  } catch (e) {
    return null;
  }
}

function fmtTime(ts) {
  const d = new Date((ts || Date.now() / 1000) * 1000);
  const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  const now = new Date();
  return d.toDateString() === now.toDateString()
    ? hm
    : `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}

/* 与电脑端 server.py 的 URL_RE 对齐：中文也当边界，免得把后面的汉字吞进链接 */
const URL_RE = /https?:\/\/[^\s<>"'`）)】\]，。；！？、\u4e00-\u9fff]+/gi;

async function openLink(url) {
  const d = await api('/api/open-url', { url });
  if (!d || !d.ok) {
    // 万一 HTTP 不通，退回原生桥再试一次
    call('open_url', url);
  }
}

/* 正文里出现的链接就地变成可点的，其余仍是纯文本 */
function fillText(el, text) {
  el.textContent = '';
  if (!text) return;
  let last = 0;
  let m;
  URL_RE.lastIndex = 0;
  while ((m = URL_RE.exec(text)) !== null) {
    const url = m[0].replace(/[.,;:!?'"）)\]】>]+$/, '');
    if (m.index > last) {
      el.appendChild(document.createTextNode(text.slice(last, m.index)));
    }
    const a = document.createElement('a');
    a.className = 'inline-lnk';
    a.textContent = url;
    a.title = '点击在电脑上打开';
    a.addEventListener('click', (e) => { e.preventDefault(); openLink(url); });
    el.appendChild(a);
    last = m.index + url.length;
    URL_RE.lastIndex = last;
  }
  if (last < text.length) {
    el.appendChild(document.createTextNode(text.slice(last)));
  }
}

/* 多个链接时，正文下面再列一份清单，一条一行，点哪条开哪条 */
function fillLinks(urls) {
  const box = $('#links');
  box.textContent = '';
  const list = Array.isArray(urls) ? urls : [];
  if (list.length < 2) {
    box.hidden = true;
    return;
  }
  list.forEach((u, i) => {
    const row = document.createElement('div');
    row.className = 'lnk-row';
    row.title = '点击在电脑上打开';

    const n = document.createElement('span');
    n.className = 'lnk-n';
    n.textContent = (i + 1) + '.';

    const t = document.createElement('span');
    t.className = 'lnk-u';
    t.textContent = u;

    row.appendChild(n);
    row.appendChild(t);
    row.addEventListener('click', () => openLink(u));
    box.appendChild(row);
  });
  box.hidden = false;
}

/* 内容量出来的高度，交给原生窗口自适应 */
function fitHeight() {
  const body = $('#body');
  const contentH = Math.min(body.scrollHeight, 470);
  const barTop = $('#bar').offsetHeight;
  const barBot = document.querySelector('.bar.bottom').offsetHeight;
  const need = Math.ceil(3 + barTop + contentH + barBot + 6);
  call('note_size', Math.max(128, Math.min(560, need)));
}

window.renderNote = function (data) {
  document.body.className = data.color || 'amber';
  fillText($('#text'), data.text || '');
  fillLinks(data.urls);
  $('#meta').textContent = data.from ? '来自 ' + data.from : '来自老师的手机';
  $('#time').textContent = fmtTime(data.ts);
  const total = data.total || 1;
  const idx = (data.index || 0) + 1;
  $('#counter').textContent = `${idx} / ${total}`;
  $('#nav').style.display = total > 1 ? 'inline-flex' : 'none';
  requestAnimationFrame(() => requestAnimationFrame(fitHeight));
};

$('#btnClose').addEventListener('click', async () => {
  if (window.pywebview && window.pywebview.api) {
    call('close_note');
    return;
  }
  const d = await api('/api/note/close', {});
  if (d && d.has && d.note && d.note.id) {
    window.renderNote(d.note);
  } else {
    document.body.style.visibility = 'hidden';
  }
});

async function nav(step) {
  if (window.pywebview && window.pywebview.api) {
    call('nav', step);
    return;
  }
  const d = await api('/api/note/nav', { step });
  if (d && d.note && d.note.id) window.renderNote(d.note);
}

$('#btnPrev').addEventListener('click', () => nav(-1));
$('#btnNext').addEventListener('click', () => nav(1));

$('#bar').addEventListener('mousedown', (e) => {
  if (e.target.closest('.x')) return;
  call('begin_drag');
});

window.addEventListener('pywebviewready', () => {
  call('note_booted');
});
