/**
 * Asking for the mail passphrase when an encrypted message is first opened (design §8.2), from
 * anywhere: `requestUnlock()` shows one pop-up (UnlockHost, in every screen) and resolves once
 * the key is unlocked, or false if the person cancels.
 */

import { Button, Field, Modal, Notice } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, apiUrl } from '../api';
import { lazy } from '../lazy';
import { reach } from '../reach';

export const answers = (): Promise<boolean> => reach(apiUrl('/health')).then((r) => r.ok, () => false);

/** The OpenPGP code, fetched the first time it's needed. */
export const pgp = lazy(() => import('./pgp'), answers);

/** For someone whose mail is encrypted: fetched as Inbox opens, so a connection that drops later can't
 * keep their mail shut. */
export async function getReady(): Promise<void> {
  if ((await api<{ has_key: boolean }>('/me/privacy')).has_key) await pgp();
}

let waiting: Array<(ok: boolean) => void> = [];
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

/** True once the key is unlocked (asking for the passphrase if it isn't yet). */
export async function requestUnlock(): Promise<boolean> {
  const p = await pgp();
  if (p.isUnlocked()) return true;
  return new Promise((resolve) => {
    waiting.push(resolve);
    notify();
  });
}

function settle(ok: boolean): void {
  const all = waiting;
  waiting = [];
  all.forEach((r) => r(ok));
  notify();
}

/** Decrypt and prepare an encrypted message for showing; null if the person didn't unlock. */
export async function openSealed(url: string, showRemote = false): Promise<import('./pgp').Opened | null> {
  if (!(await requestUnlock())) return null;
  // Always from this page's own address (the server may name itself differently behind a proxy).
  const own = new URL(url, location.href);
  const answer = await reach(own.pathname + own.search, { credentials: 'same-origin' });
  if (!answer.ok) throw new Error(`The message couldn't be fetched (${answer.status}).`);
  return (await pgp()).open(await answer.text(), showRemote);
}

export function UnlockHost() {
  const [, redraw] = useState(0);
  useEffect(() => {
    const l = () => redraw((n) => n + 1);
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, []);
  const [passphrase, setPassphrase] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!waiting.length) return null;
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const key = await reach(apiUrl('/me/privacy/key'), { credentials: 'same-origin' });
      if (!key.ok) throw new Error("Your key couldn't be fetched.");
      const ok = await (await pgp()).unlock(await key.text(), passphrase);
      if (!ok) { setError("That isn't your mail passphrase."); return; }
      setPassphrase('');
      settle(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Your mail passphrase" intro="Your mail is encrypted so only you can read it." onClose={() => settle(false)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <Field label="Mail passphrase" type="password" value={passphrase} onValue={setPassphrase}
                 hint="It stays in this browser until you close the page." />
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy} disabled={!passphrase}>Unlock</Button>
          <Button onClick={() => settle(false)}>Not now</Button>
        </div>
      </form>
    </Modal>
  );
}
