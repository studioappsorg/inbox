/**
 * My settings > Privacy: only I can read my mail (design §8.2). Turning it on makes a key here, in
 * the browser, locks it with a passphrase only the person knows, and has them keep a recovery file
 * first. Then: encrypt the mail already there, download the key (for Thunderbird), change the
 * passphrase (or set a new one from the recovery file), or turn it off.
 */

import { Button, Card, Checkbox, Field, Modal, Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, apiUrl } from '../api';
import { pgp } from '../crypto/unlock';
import { useSession } from '../session';
import { describe, useAction, useLoad } from '../ui';

interface Status {
  on: boolean;
  has_key: boolean;
  fingerprint?: string;
  since?: string;
  existing?: { state: 'not-started' | 'running' | 'done'; done: number; total: number };
}

function download(name: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: 'application/pgp-keys' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const MIN = 10;

export function Privacy() {
  const [status, reload] = useLoad(() => api<Status>('/me/privacy'), []);
  const [turning, setTurning] = useState(false);
  const [changing, setChanging] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();
  if (status.state === 'error') return <Notice tone="error">{status.error}</Notice>;
  if (status.state !== 'ready') return null;
  const s = status.data;
  const existing = s.existing;
  return (
    <>
      <Card title="Only I can read my mail">
        {s.on ? (
          <>
            <p><strong>On.</strong> New mail is encrypted as it arrives, with your own key. Only you can read it: not
              the owner, not whoever runs the server. It opens here with your mail passphrase.</p>
            {existing && existing.state !== 'done' && (
              existing.state === 'running'
                ? <Notice>Encrypting the mail that was already here: {existing.done} of about {existing.total} so far. It carries on with this page closed.</Notice>
                : <div class="actions"><Button variant="primary" busy={busy} onClick={() => void run(async () => { await api('/me/privacy/existing', 'POST'); reload(); })}>Encrypt my existing mail</Button>
                    <span class="muted">Mail from before you turned this on is still readable on the server.</span></div>
            )}
            {existing?.state === 'done' && <p class="muted">Your existing mail is encrypted too.</p>}
            <div class="actions">
              <a class="btn" href={apiUrl('/me/privacy/key')} download="my-mail-key.asc">Download my key</a>
              <Button onClick={() => setChanging(true)}>Change passphrase…</Button>
              {asking
                ? <><Button variant="danger" busy={busy} onClick={() => void run(async () => { await api('/me/privacy', 'DELETE'); setAsking(false); reload(); })}>Yes, turn it off</Button>
                    <Button onClick={() => setAsking(false)}>Keep it on</Button></>
                : <Button variant="danger" onClick={() => setAsking(true)}>Turn off…</Button>}
            </div>
            {asking && <Notice tone="warning">New mail will be stored readable again. Mail already encrypted stays encrypted, and still opens with your passphrase.</Notice>}
            <p class="small muted">The key you download is locked with your passphrase. Thunderbird (and FairEmail with OpenKeychain on Android) can use it to read your encrypted mail.</p>
          </>
        ) : (
          <>
            <p>Have your mail encrypted with a key only you hold, so nobody else can read it: not the owner, not
              whoever runs the server, not anyone who gets a copy of it.</p>
            <ul class="plain-list">
              <li>• You'll have a <strong>mail passphrase</strong>, separate from your sign-in password. Inbox asks for it once each time you open it.</li>
              <li>• You'll keep a <strong>recovery file</strong>. Without the passphrase or that file, encrypted mail can never be read again, by anyone.</li>
              <li>• Search finds mail by who it's from, its subject and date, not words inside it. Subjects and senders stay readable.</li>
              <li>• Phones' and computers' own mail apps can't open encrypted mail unless they support OpenPGP (Thunderbird does).</li>
              <li>• Rules, the spam filter and out-of-office still work: the server does them as mail arrives, then encrypts it.</li>
            </ul>
            {s.has_key && <Notice>You've used this before: turning it on again uses your existing key and passphrase.</Notice>}
            <div class="actions">
              {s.has_key
                ? <Button variant="primary" busy={busy} onClick={() => void run(async () => { await turnOnAgain(); reload(); })}>Turn it on again</Button>
                : <Button variant="primary" onClick={() => setTurning(true)}>Turn on…</Button>}
            </div>
          </>
        )}
        {error && <Notice tone="error">{error}</Notice>}
      </Card>
      {turning && <TurnOn onClose={(done) => { setTurning(false); if (done) reload(); }} />}
      {changing && <ChangePassphrase onClose={() => setChanging(false)} />}
    </>
  );
}

/** Back on with the key already kept: its public half is in the locked key. */
async function turnOnAgain(): Promise<void> {
  const locked = await (await fetch(apiUrl('/me/privacy/key'), { credentials: 'same-origin' })).text();
  const openpgp = await import('openpgp');
  const key = await openpgp.readPrivateKey({ armoredKey: locked });
  await api('/me/privacy', 'POST', { public_key: key.toPublic().armor(), locked_private_key: locked });
}

function TurnOn({ onClose }: { onClose: (done: boolean) => void }) {
  const { session } = useSession();
  const [step, setStep] = useState<'passphrase' | 'recovery'>('passphrase');
  const [first, setFirst] = useState('');
  const [second, setSecond] = useState('');
  const [made, setMade] = useState<{ publicKey: string; lockedPrivateKey: string; recovery: string } | null>(null);
  const [saved, setSaved] = useState(false);
  const [kept, setKept] = useState(false);
  const [busy, error, run, setError] = useAction();
  const address = session.mailbox?.address ?? '';
  const make = () => run(async () => {
    if (first.length < MIN) { setError(`Use at least ${MIN} characters: a few words together is easy to remember.`); return; }
    if (first !== second) { setError("The two passphrases aren't the same."); return; }
    setMade(await (await pgp()).makeKey(session.user.name, address, first));
    setStep('recovery');
  });
  const turnOn = () => run(async () => {
    if (!made) return;
    await api('/me/privacy', 'POST', { public_key: made.publicKey, locked_private_key: made.lockedPrivateKey });
    await (await pgp()).unlock(made.lockedPrivateKey, first);
    onClose(true);
  });
  return (
    <Modal title="Only I can read my mail" onClose={() => onClose(false)}>
      {step === 'passphrase' ? (
        <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void make(); }}>
          <div class="ui-modal__body">
            <p>Choose a <strong>mail passphrase</strong>. It's separate from your sign-in password, and nobody can reset it for you.</p>
            <Field label="Mail passphrase" type="password" value={first} onValue={setFirst} hint={`At least ${MIN} characters: a few words together works well.`} />
            <Field label="The same again" type="password" value={second} onValue={setSecond} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Next</Button><Button onClick={() => onClose(false)}>Cancel</Button></div>
        </form>
      ) : (
        <>
          <div class="ui-modal__body">
            <p>Download your <strong>recovery file</strong> and keep it somewhere safe, away from this computer (a USB
              stick in a drawer, or a password manager). If you forget your passphrase, it's the only way back in.</p>
            <Notice tone="warning">Anyone with the recovery file can read your mail, so keep it as carefully as a house key.
              Without it or your passphrase, encrypted mail can never be read again: not by you, the owner or support.</Notice>
            <div class="actions">
              <Button variant="primary" onClick={() => { if (made) download(`inbox-recovery-${address}.asc`, made.recovery); setSaved(true); }}>Download the recovery file</Button>
            </div>
            <Checkbox label="I've kept the recovery file somewhere safe" checked={kept} onChecked={setKept} disabled={!saved} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot">
            <Button variant="primary" busy={busy} disabled={!kept} onClick={() => void turnOn()}>Turn it on</Button>
            <Button onClick={() => onClose(false)}>Cancel</Button>
          </div>
        </>
      )}
    </Modal>
  );
}

function ChangePassphrase({ onClose }: { onClose: () => void }) {
  const [old, setOld] = useState('');
  const [recovery, setRecovery] = useState<string | null>(null);
  const [first, setFirst] = useState('');
  const [second, setSecond] = useState('');
  const [done, setDone] = useState(false);
  const [busy, error, run, setError] = useAction();
  const save = () => run(async () => {
    if (first.length < MIN) { setError(`Use at least ${MIN} characters.`); return; }
    if (first !== second) { setError("The two new passphrases aren't the same."); return; }
    const p = await pgp();
    let locked: string;
    try {
      locked = recovery
        ? await p.relock({ recovery }, first)
        : await p.relock({ locked: await (await fetch(apiUrl('/me/privacy/key'), { credentials: 'same-origin' })).text(), passphrase: old }, first);
    } catch (e) {
      setError(describe(e));
      return;
    }
    await api('/me/privacy/key', 'PUT', { locked_private_key: locked });
    p.forget();
    setDone(true);
  });
  return (
    <Modal title="Change your mail passphrase" onClose={onClose}>
      {done ? (
        <>
          <div class="ui-modal__body"><Notice tone="success">Changed. Use the new passphrase from now on (on every computer).</Notice></div>
          <div class="ui-modal__foot"><Button variant="primary" onClick={onClose}>Done</Button></div>
        </>
      ) : (
        <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <div class="ui-modal__body">
            {recovery
              ? <Notice>Using your recovery file. <button type="button" class="link-button" onClick={() => setRecovery(null)}>Use the old passphrase instead</button></Notice>
              : <>
                  <Field label="Current passphrase" type="password" value={old} onValue={setOld} />
                  <label class="small">Forgot it? Use your recovery file:{' '}
                    <input type="file" accept=".asc,.txt,.key" onChange={(e) => {
                      const f = e.currentTarget.files?.[0];
                      if (f) void f.text().then(setRecovery);
                    }} />
                  </label>
                </>}
            <Field label="New passphrase" type="password" value={first} onValue={setFirst} />
            <Field label="The same again" type="password" value={second} onValue={setSecond} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Change it</Button><Button onClick={onClose}>Cancel</Button></div>
        </form>
      )}
    </Modal>
  );
}
