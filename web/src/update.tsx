/**
 * Noticing that Inbox has been updated while this page stayed open. A phone keeps an installed app in
 * memory for days, so without this it goes on running the old version, with faults long since fixed.
 *
 * Checked when Inbox comes back into view, when the connection returns, and now and then while it's in
 * view. Coming back with nothing open, it just reloads; otherwise a line offers to.
 */

import { Button } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api } from './api';
import { Ic } from './icons';

const MINE: string = (window as unknown as { __VERSION__?: string }).__VERSION__ ?? '';
const EVERY_MS = 10 * 60_000;
const TRIED = 'ib_updated_to';

/** Something someone could lose, or lose their place in: a window, a pop-up, a note, half-typed words. */
function inUse(): boolean {
  if (document.querySelector('.mail-window, dialog[open], .notes__open [contenteditable="true"]')) return true;
  const at = document.activeElement;
  return (at instanceof HTMLInputElement || at instanceof HTMLTextAreaElement) && at.value !== '';
}

/** Once for each version, so if the old page somehow comes back it can't go round and round. */
function firstTry(version: string): boolean {
  try {
    if (sessionStorage.getItem(TRIED) === version) return false;
    sessionStorage.setItem(TRIED, version);
    return true;
  } catch { return false; }
}

export function UpdateNotice() {
  const [ready, setReady] = useState<string | null>(null);
  const [hidden, setHidden] = useState<string | null>(null);
  useEffect(() => {
    if (!MINE) return;
    let current = true;
    const check = async (returning: boolean) => {
      if (document.visibilityState !== 'visible') return;
      const now = await api<{ version?: string }>('/health').then((h) => h.version, () => undefined);
      if (!current || !now || now === MINE) return;
      if (returning && !inUse() && firstTry(now)) location.reload();
      else setReady(now);
    };
    const back = () => { if (document.visibilityState === 'visible') void check(true); };
    // Shown again from the browser's own memory, exactly as it was left.
    const shown = (e: PageTransitionEvent) => { if (e.persisted) void check(true); };
    const online = () => void check(false);
    const timer = window.setInterval(() => void check(false), EVERY_MS);
    document.addEventListener('visibilitychange', back);
    window.addEventListener('pageshow', shown);
    window.addEventListener('online', online);
    return () => {
      current = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', back);
      window.removeEventListener('pageshow', shown);
      window.removeEventListener('online', online);
    };
  }, []);
  if (!ready || hidden === ready) return null;
  return (
    <div class="update-notice" role="status">
      <span>Inbox has been updated.</span>
      <Button variant="primary" onClick={() => location.reload()}>Reload</Button>
      <button type="button" class="update-notice__close" aria-label="Not now" title="Not now" onClick={() => setHidden(ready)}><Ic name="x" /></button>
    </div>
  );
}
