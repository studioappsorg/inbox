/*
 * Inbox's service worker: lets it be installed as an app, and open without a connection. Everything
 * comes from the server first, so an update shows straight away; the copy kept here is only for when
 * the server can't be reached. Only the app itself (page, scripts, styles, icons) is kept: never
 * mail, files or anything else from /api or /p.
 */
const KEPT = 'inbox-app-1';
const HOME = new URL('./', self.registration.scope);
const ours = (url) => url.origin === HOME.origin && url.pathname.startsWith(HOME.pathname);
const APP_FILE = /^(app\.js|look\.js|styles\.css|manifest\.webmanifest|[a-z0-9-]+\.png|chunks\/[\w.-]+\.js)$/;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(names.filter((n) => n.startsWith('inbox-app-') && n !== KEPT).map((n) => caches.delete(n))))
      .then(() => self.clients.claim()),
  );
});

async function serverFirst(request, key) {
  const kept = await caches.open(KEPT);
  try {
    const answer = await fetch(request);
    if (answer.ok && !answer.redirected) await kept.put(key, answer.clone()).catch(() => undefined);
    return answer;
  } catch (error) {
    const copy = await kept.match(key);
    if (copy) return copy;
    throw error;
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== 'GET' || !ours(url)) return;
  const path = url.pathname.slice(HOME.pathname.length);
  // Every screen is the same page: one copy does for all of them.
  if (request.mode === 'navigate') {
    if (/^(api|p|s|dav|\.well-known)(\/|$)/.test(path)) return;
    event.respondWith(serverFirst(request, HOME.href));
  } else if (APP_FILE.test(path)) {
    event.respondWith(serverFirst(request, url.href));
  }
});
