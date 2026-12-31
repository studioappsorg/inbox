/**
 * My settings > Privacy: only I can read my mail (design §8.2). Turning it on makes a key here, in
 * the browser, locks it with a passphrase only the person knows, and has them keep a recovery file
 * first. Then: encrypt the mail already there, download the key (for Thunderbird), change the
 * passphrase (or set a new one from the recovery file), or turn it off.
 */

import { Button, Card, Checkbox, Field, Modal, Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, apiUrl } from '../api';
import { answers, pgp } from '../crypto/unlock';
import { lazy } from '../lazy';
import { useSession } from '../session';
import { reach } from '../reach';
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
  const since = s.since ? new Date(s.since).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' }) : '';
  return (
    <>
      <Card title="Only I can read my mail">
        {s.on ? (
          <div class="privacy">
            <p class="privacy__status"><span class="privacy__on">On</span>{since && <span class="muted">since {since}</span>}</p>
            <p>New mail is encrypted as soon as it arrives. Only you can read it. To open it here, you enter
              your mail passphrase.</p>

            <h3>Older mail</h3>
            {existing?.state === 'done' && <p>Your older mail is encrypted too.</p>}
            {existing?.state === 'running' && (
              <Notice>Encrypting your older mail: {existing.done} of about {existing.total} done. You can close this
                page: it carries on without you.</Notice>
            )}
            {(!existing || existing.state === 'not-started') && (
              <>
                <p>Mail you received before you turned this on isn't encrypted yet.</p>
                <div class="actions">
                  <Button variant="primary" busy={busy} onClick={() => void run(async () => { await api('/me/privacy/existing', 'POST'); reload(); })}>
                    Encrypt my older mail
                  </Button>
                </div>
              </>
            )}

            <h3>Your key and passphrase</h3>
            <p>To read your encrypted mail in another app, download your key. It works in Thunderbird, and in
              FairEmail with OpenKeychain on Android. The key is locked with your passphrase, so it's safe to keep.</p>
            <div class="actions">
              <a class="btn" href={apiUrl('/me/privacy/key')} download="my-mail-key.asc">Download my key</a>
              <Button onClick={() => setChanging(true)}>Change my passphrase…</Button>
            </div>

            <h3>Turn it off</h3>
            <p>New mail will be stored unencrypted again. Mail that's already encrypted stays encrypted, and you
              can still read it with your passphrase.</p>
            <div class="actions">
              {asking
                ? <>
                    <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api('/me/privacy', 'DELETE'); setAsking(false); reload(); })}>Yes, turn it off</Button>
                    <Button onClick={() => setAsking(false)}>Keep it on</Button>
                  </>
                : <Button variant="danger" onClick={() => setAsking(true)}>Turn off…</Button>}
            </div>
          </div>
        ) : (
          <div class="privacy">
            <p class="privacy__lead">Lock your mail with a key that only you have. Then nobody else can read your
              messages: not the business owner, not the people who run the server, and not anyone who gets a copy
              of its files.</p>

            <h3>How it works</h3>
            <ol class="privacy__list">
              <li>You choose a <strong>mail passphrase</strong>. It's different from the password you sign in with.</li>
              <li>You download a <strong>recovery file</strong> and keep it somewhere safe, in case you forget the passphrase.</li>
              <li>From then on, new mail is encrypted as it arrives. The first time you open an encrypted message
                on each visit, Inbox asks for your passphrase.</li>
            </ol>

            <h3>Good to know</h3>
            <ul class="privacy__list">
              <li><strong>Nobody can reset it for you.</strong> If you lose both the passphrase and the recovery file,
                your encrypted mail can never be read again, by anyone.</li>
              <li><strong>Search is narrower.</strong> You can still search by sender, subject and date, but not by words
                in the message. Senders and subjects aren't encrypted.</li>
              <li><strong>Other mail apps need OpenPGP.</strong> The mail app on your phone or computer can only read
                encrypted mail if it supports OpenPGP, as Thunderbird does.</li>
              <li><strong>Everything else keeps working.</strong> Rules, the spam filter and out-of-office replies happen
                as mail arrives, before it's encrypted.</li>
            </ul>

            {s.has_key && <Notice>You've used this before. Turning it back on uses the same key and passphrase.</Notice>}
            <div class="actions privacy__go">
              {s.has_key
                ? <Button variant="primary" busy={busy} onClick={() => void run(async () => { await turnOnAgain(); reload(); })}>Turn it back on</Button>
                : <Button variant="primary" onClick={() => setTurning(true)}>Turn on encryption…</Button>}
            </div>
          </div>
        )}
        {error && <Notice tone="error">{error}</Notice>}
      </Card>
      {turning && <TurnOn onClose={(done) => { setTurning(false); if (done) reload(); }} />}
      {changing && <ChangePassphrase onClose={() => setChanging(false)} />}
    </>
  );
}

const openPgp = lazy(() => import('openpgp'), answers);

/** Back on with the key already kept: its public half is in the locked key. */
async function turnOnAgain(): Promise<void> {
  const locked = await (await reach(apiUrl('/me/privacy/key'), { credentials: 'same-origin' })).text();
  const openpgp = await openPgp();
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
    if (first.length < MIN) { setError(`Use at least ${MIN} characters. A few words together is easy to remember.`); return; }
    if (first !== second) { setError("The two passphrases don't match."); return; }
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
    <Modal title="Turn on encryption" onClose={() => onClose(false)}>
      {step === 'passphrase' ? (
        <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void make(); }}>
          <div class="ui-modal__body">
            <p class="muted">Step 1 of 2</p>
            <p>Choose a <strong>mail passphrase</strong>. It's different from the password you sign in with, and
              nobody can reset it for you, so pick something you'll remember.</p>
            <Field label="Mail passphrase" type="password" value={first} onValue={setFirst} hint={`At least ${MIN} characters. A few words together is easy to remember.`} />
            <Field label="Type it again" type="password" value={second} onValue={setSecond} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Next</Button><Button onClick={() => onClose(false)}>Cancel</Button></div>
        </form>
      ) : (
        <>
          <div class="ui-modal__body">
            <p class="muted">Step 2 of 2</p>
            <p>Download your <strong>recovery file</strong>. If you ever forget your passphrase, it's the only way
              back into your mail.</p>
            <p>Keep it somewhere safe and away from this computer, such as a password manager or a USB stick in a drawer.</p>
            <Notice tone="warning">Anyone who has the recovery file can read your mail, so look after it like a house key.
              If you lose both the file and your passphrase, nobody can get your encrypted mail back: not you, the
              business owner or support.</Notice>
            <div class="actions">
              <Button variant="primary" onClick={() => { if (made) download(`inbox-recovery-${address}.asc`, made.recovery); setSaved(true); }}>Download the recovery file</Button>
            </div>
            <Checkbox label="I've put the recovery file somewhere safe" checked={kept} onChecked={setKept} disabled={!saved} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot">
            <Button variant="primary" busy={busy} disabled={!kept} onClick={() => void turnOn()}>Turn on encryption</Button>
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
    if (first !== second) { setError("The two new passphrases don't match."); return; }
    const p = await pgp();
    let locked: string;
    try {
      locked = recovery
        ? await p.relock({ recovery }, first)
        : await p.relock({ locked: await (await reach(apiUrl('/me/privacy/key'), { credentials: 'same-origin' })).text(), passphrase: old }, first);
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
          <div class="ui-modal__body"><Notice tone="success">Your passphrase is changed. Use the new one from now on, on every computer.</Notice></div>
          <div class="ui-modal__foot"><Button variant="primary" onClick={onClose}>Done</Button></div>
        </>
      ) : (
        <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <div class="ui-modal__body">
            {recovery
              ? <Notice>Using your recovery file instead of your current passphrase. <button type="button" class="link-button" onClick={() => setRecovery(null)}>Use my current passphrase</button></Notice>
              : <>
                  <Field label="Current passphrase" type="password" value={old} onValue={setOld} />
                  <label class="small privacy__recovery">Forgotten it? Choose your recovery file instead:{' '}
                    <input type="file" accept=".asc,.txt,.key" onChange={(e) => {
                      const f = e.currentTarget.files?.[0];
                      if (f) void f.text().then(setRecovery);
                    }} />
                  </label>
                </>}
            <Field label="New passphrase" type="password" value={first} onValue={setFirst} />
            <Field label="Type the new one again" type="password" value={second} onValue={setSecond} />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Change passphrase</Button><Button onClick={onClose}>Cancel</Button></div>
        </form>
      )}
    </Modal>
  );
}
