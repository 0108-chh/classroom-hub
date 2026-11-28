/* 课堂摆渡 · 离线外壳
 *
 * 作用只有一个：公网地址换了之后，手机上「添加到主屏幕」的那个图标
 * 还能照常打开。打开后页面自己通过信道找到电脑的新地址。
 */
const CACHE = 'cb-shell-v2';
const SHELL = ['/m', '/static/m.css', '/static/m.js', '/static/mqtt.min.js', '/manifest.webmanifest'];

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE)
      .then((c) => Promise.allSettled(SHELL.map((u) => c.add(u))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== location.origin) return;      // 跨源（换地址后的 API）一律直连
  if (url.pathname.startsWith('/api/')) return;    // 接口不缓存

  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req)
        .then((r) => {
          const copy = r.clone();
          caches.open(CACHE).then((c) => c.put('/m', copy)).catch(() => {});
          return r;
        })
        .catch(() => caches.match('/m').then((hit) => hit || caches.match('/')))
    );
    return;
  }

  e.respondWith(
    caches.match(req).then((hit) => {
      if (hit) {
        fetch(req).then((r) => {
          caches.open(CACHE).then((c) => c.put(req, r)).catch(() => {});
        }).catch(() => {});
        return hit;
      }
      return fetch(req).then((r) => {
        caches.open(CACHE).then((c) => c.put(req, r.clone())).catch(() => {});
        return r;
      });
    })
  );
});
