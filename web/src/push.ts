/** Notifications on this device: turning them on and off, and keeping the server up to date with where
 * to send them. They're shown by the service worker (pwa/sw.js); server/…/push.py sends them. */

import { api } from './api';
import { installed } from './phone';
import { BASE, HUB, navigate } from './router';

export interface PushDevice {
  id: string;
  /** SHA-256 of its push address: how this browser knows which one is itself. */
  device: string;
  label: string;
  mail: boolean;
  calendar: boolean;
  private: boolean;
  shared: string[];
  created_at: string;
}
export interface PushStatus {
  key: string;
  /** Only I can read my mail is on: mail notifications never say who or what. */
  encrypted: boolean;
  shared: Array<{ id: string; address: string }>;
  devices: PushDevice[];
}
export interface Choices { mail: boolean; calendar: boolean; private: boolean; shared: string[] }
export const USUAL: Choices = { mail: true, calendar: true, private: false, shared: [] };

/** `home-screen`: an iPhone or iPad, where only the app on the Home Screen can show them. */
export type Can = 'yes' | 'home-screen' | 'refused' | 'no';

const apple = (): boolean => /iPhone|iPad/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);

export function can(): Can {
  if (apple() && !installed()) return 'home-screen';
  if (HUB || !window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) return 'no';
  return Notification.permission === 'denied' ? 'refused' : 'yes';
}

/** What to call this device in the list. */
export function thisDevice(): string {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (apple()) return 'iPad';
  if (/Android/.test(ua)) return /Mobile/.test(ua) ? 'Android phone' : 'Android tablet';
  const on = /Windows/.test(ua) ? 'Windows PC' : /Mac/.test(ua) ? 'Mac' : /CrOS/.test(ua) ? 'Chromebook' : 'Computer';
  const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : '';
  return browser ? `${on}, ${browser}` : on;
}

// ---------------------------------------------------------------------------- remembered here

const KEPT = 'ib_push';

/** What was chosen on this device and by whom, so signing in again picks up where it left off. */
function kept(): (Choices & { user: string }) | null {
  try {
    const found = JSON.parse(localStorage.getItem(KEPT) ?? 'null') as (Choices & { user: string }) | null;
    return found && typeof found.user === 'string' ? { ...USUAL, ...found } : null;
  } catch { return null; }
}
function keep(value: (Choices & { user: string }) | null): void {
  try {
    if (value) localStorage.setItem(KEPT, JSON.stringify(value));
    else localStorage.removeItem(KEPT);
  } catch { /* private browsing: it's asked for again next time */ }
}

// ---------------------------------------------------------------------------- on and off

const bytes = (text: string): Uint8Array =>
  Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
const text = (buffer: ArrayBuffer | null): string =>
  btoa(String.fromCharCode(...new Uint8Array(buffer ?? new ArrayBuffer(0)))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

async function worker(): Promise<ServiceWorkerRegistration> {
  await navigator.serviceWorker.register(`${BASE}/sw.js`);
  return navigator.serviceWorker.ready;
}

export async function fingerprint(endpoint: string): Promise<string> {
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join('');
}

/** This device's entry in the list, if it has notifications on. */
export async function mine(status: PushStatus): Promise<PushDevice | null> {
  if (can() !== 'yes') return null;
  const now = await (await worker()).pushManager.getSubscription();
  if (!now) return null;
  const id = await fingerprint(now.endpoint);
  return status.devices.find((d) => d.device === id) ?? null;
}

async function subscription(key: string): Promise<PushSubscription> {
  const { pushManager } = await worker();
  const now = await pushManager.getSubscription();
  if (now && text(now.options.applicationServerKey) === key) return now;
  await now?.unsubscribe(); // made for another install's key: nothing could be sent to it
  return pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) as BufferSource });
}

/** Turn them on here, or change what this device is told. Asks the person the first time, so call it
 * from a press of a button. False: they said no. */
export async function turnOn(user: string, status: PushStatus, choices: Choices): Promise<PushStatus | false> {
  if (Notification.permission !== 'granted' && (await Notification.requestPermission()) !== 'granted') return false;
  return tell(user, await subscription(status.key), choices);
}

async function tell(user: string, sub: PushSubscription, choices: Choices): Promise<PushStatus> {
  const { mail, calendar, private: hidden, shared } = choices;
  const answer = await api<PushStatus>('/me/push', 'PUT', {
    endpoint: sub.endpoint, p256dh: text(sub.getKey('p256dh')), auth: text(sub.getKey('auth')), label: thisDevice(),
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC', mail, calendar, private: hidden, shared,
  });
  keep({ user, mail, calendar, private: hidden, shared });
  return answer;
}

export async function turnOff(device: PushDevice): Promise<PushStatus> {
  const answer = await api<PushStatus>(`/me/push/${device.id}`, 'DELETE');
  keep(null);
  await (await (await worker()).pushManager.getSubscription())?.unsubscribe();
  return answer;
}

/** Each time Inbox opens: phones give out new push addresses now and then, and a new sign-in needs
 * them too. Someone else signing in here doesn't get, or keep, the last person's. */
export async function keepUp(user: string): Promise<void> {
  if (HUB || can() !== 'yes' || Notification.permission !== 'granted') return;
  const chosen = kept();
  if (!chosen) return;
  if (chosen.user !== user) {
    keep(null);
    await (await (await worker()).pushManager.getSubscription())?.unsubscribe();
    return;
  }
  const status = await api<PushStatus>('/me/push');
  await tell(user, await subscription(status.key), chosen);
}

/** At start-up: a tapped notification opens its email or day here, and those showing go once Inbox
 * is in front. */
export function startPush(): void {
  if (HUB || !('serviceWorker' in navigator)) return;
  navigator.serviceWorker.addEventListener('message', (e: MessageEvent<{ open?: unknown }>) => {
    const to = e.data?.open;
    if (typeof to === 'string' && to.startsWith(`${BASE}/`)) navigate(to.slice(BASE.length));
  });
  const clear = () => {
    if (document.visibilityState !== 'visible') return;
    void navigator.serviceWorker.getRegistration()
      .then((r) => r?.getNotifications()).then((all) => all?.forEach((n) => n.close())).catch(() => undefined);
  };
  document.addEventListener('visibilitychange', clear);
  clear();
}
