/** Inbox on a phone, and as an installed app: whether this is a phone-sized screen, the phone's Back
 * closing what's open, and installing (the page's manifest and service worker are in src/pwa). */

import { PHONE } from '@studioapps/ui';
import { useEffect, useRef, useState } from 'preact/hooks';
import { BASE, HUB } from './router';

const query = matchMedia(`(max-width: ${PHONE}px)`);

export function usePhone(): boolean {
  const [phone, setPhone] = useState(query.matches);
  useEffect(() => {
    const changed = () => setPhone(query.matches);
    query.addEventListener('change', changed);
    return () => query.removeEventListener('change', changed);
  }, []);
  return phone;
}

// ---------------------------------------------------------------------------- Back

const open: Array<{ id: number; close: () => void }> = [];
let made = 0;
let ours = 0; // steps back we took ourselves, tidying up: not the person pressing Back

window.addEventListener('popstate', () => {
  if (ours > 0) { ours -= 1; return; }
  open.pop()?.close();
});

/** While `on`, the phone's Back button (or swipe) closes this instead of leaving the screen. */
export function useBackCloses(on: boolean, close: () => void): void {
  const latest = useRef(close);
  latest.current = close;
  useEffect(() => {
    if (!on) return;
    const id = ++made;
    history.pushState({ ...history.state, inboxOpen: id }, '');
    open.push({ id, close: () => latest.current() });
    return () => {
      const at = open.findIndex((o) => o.id === id);
      if (at < 0) return; // Back closed it
      open.splice(at, 1);
      if ((history.state as { inboxOpen?: number } | null)?.inboxOpen === id) {
        ours += 1;
        history.back();
      }
    };
  }, [on]);
}

// ---------------------------------------------------------------------------- installing

interface InstallPrompt extends Event { prompt: () => Promise<unknown> }
let offer: InstallPrompt | null = null;
const offerListeners = new Set<() => void>();
const offered = (next: InstallPrompt | null) => { offer = next; offerListeners.forEach((l) => l()); };

/** At start-up. Behind StudioHub there's nothing to install: the hub is what people open. */
export function startApp(): void {
  const colour = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  // The phone's own bar at the top takes the colour of Inbox's.
  const tint = () => colour?.setAttribute('content', getComputedStyle(document.documentElement).getPropertyValue('--ui-surface').trim());
  tint();
  new MutationObserver(tint).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  window.addEventListener('studiolook', tint);
  if (HUB) return;
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); offered(e as InstallPrompt); });
  window.addEventListener('appinstalled', () => offered(null));
  if ('serviceWorker' in navigator && window.isSecureContext) {
    void navigator.serviceWorker.register(`${BASE}/sw.js`).catch(() => undefined);
  }
}

export const installed = (): boolean =>
  matchMedia('(display-mode: standalone)').matches || (navigator as { standalone?: boolean }).standalone === true;

/** The browser's own "install this app", when it offers one (Chrome and Edge; not iPhones). */
export function useInstall(): (() => void) | null {
  const [, redraw] = useState(0);
  useEffect(() => {
    const l = () => redraw((n) => n + 1);
    offerListeners.add(l);
    return () => { offerListeners.delete(l); };
  }, []);
  const now = offer;
  return now && (() => { void now.prompt().finally(() => offered(null)); });
}

/** Unread mail on the installed app's icon, where the device shows that. */
export function badge(count: number): void {
  const nav = navigator as { setAppBadge?: (n: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
  if (HUB || !installed()) return;
  void (count ? nav.setAppBadge?.(count) : nav.clearAppBadge?.())?.catch(() => undefined);
}
