/*
 * Inbox's service worker: lets it be installed as an app, and open without a connection. Everything
 * comes from the server first, so an update shows straight away; the copy kept here is only for when
 * the server can't be reached. Only the app itself (page, scripts, styles, icons) is kept: never
 * mail, files or anything else from /api or /p.
 *
 * It also shows notifications (src/push.ts turns them on; server push.py sends them).
 */
const KEPT = 'inbox-app-2';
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

/** A script that's really a script: never a page that answered in its place. */
const fits = (key, answer) => !key.endsWith('.js') || (answer.headers.get('content-type') || '').includes('javascript');

async function serverFirst(request, key) {
  const kept = await caches.open(KEPT);
  try {
    const answer = await fetch(request);
    if (answer.ok && !answer.redirected && fits(key, answer)) await kept.put(key, answer.clone()).catch(() => undefined);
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
    // Kept without ?v=, so the next version's takes this one's place.
    event.respondWith(serverFirst(request, url.origin + url.pathname));
  }
});

// ---------------------------------------------------------------------------- notifications

/** Something must always be shown: Apple stops an app's notifications if a message shows nothing. */
self.addEventListener('push', (event) => {
  let note = {};
  try { note = event.data.json().notification || {}; } catch { /* shown as below */ }
  const badge = Number(note.app_badge);
  event.waitUntil(Promise.all([
    self.registration.showNotification(note.title || 'Something new in Inbox', {
      body: note.body || '', tag: note.tag || undefined, icon: new URL('icon-192.png', HOME).href,
      data: { link: note.navigate || HOME.href },
    }),
    Number.isInteger(badge) && navigator.setAppBadge ? navigator.setAppBadge(badge).catch(() => undefined) : undefined,
  ]));
});

/** Tapped: Inbox where it's already open, or opened. */
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  let to = HOME;
  try { to = new URL(event.notification.data.link, HOME); } catch { /* its home */ }
  if (!ours(to)) to = HOME;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const page = open.find((c) => c.visibilityState === 'visible') || open[0];
    if (!page) return self.clients.openWindow(to.href);
    page.postMessage({ open: to.pathname + to.search });
    return page.focus().catch(() => undefined);
  })());
});
