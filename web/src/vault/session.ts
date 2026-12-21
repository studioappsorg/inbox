/**
 * My Vault, unlocked or not. The vault key lives only in this page's memory: closing or reloading
 * the tab locks it, and so do 15 minutes without using Inbox (a fixed, sensible default).
 */

import type { Unlocked } from './core';

export const LOCK_AFTER_MS = 15 * 60 * 1000;

let unlocked: Unlocked | null = null;
let lastUsed = 0;
let timer: ReturnType<typeof setInterval> | null = null;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

const used = () => { lastUsed = Date.now(); };

export function current(): Unlocked | null {
  if (unlocked && Date.now() - lastUsed > LOCK_AFTER_MS) lock();
  return unlocked;
}

export function setUnlocked(vault: Unlocked): void {
  unlocked = vault;
  used();
  if (!timer) {
    for (const event of ['pointerdown', 'keydown', 'wheel', 'touchstart']) {
      addEventListener(event, used, { passive: true, capture: true });
    }
    timer = setInterval(() => { if (unlocked && Date.now() - lastUsed > LOCK_AFTER_MS) lock(); }, 15_000);
  }
  notify();
}

export function lock(): void {
  unlocked = null;
  if (timer) {
    clearInterval(timer);
    timer = null;
    for (const event of ['pointerdown', 'keydown', 'wheel', 'touchstart']) removeEventListener(event, used, { capture: true });
  }
  notify();
}

export function onChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Copy a secret, and clear the clipboard again after 30 seconds. */
export async function copySecret(text: string): Promise<void> {
  await navigator.clipboard.writeText(text);
  setTimeout(() => {
    navigator.clipboard.readText().then((now) => (now === text ? navigator.clipboard.writeText('') : undefined))
      .catch(() => navigator.clipboard.writeText('').catch(() => undefined));
  }, 30_000);
}
