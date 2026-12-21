/**
 * Signing in on its own, without StudioHub (server: signin.py): the sign-in screen with its second
 * step and passkeys, a forgotten password, the page a link by email opens (an invitation or a
 * reset), and My settings > Sign-in.
 */

import { Button, Field, Modal, Notice, createPasskey, passkeysSupported, usePasskey } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type Session } from '../api';
import { Ic } from '../icons';
import { describe, useAction, useLoad } from '../ui';

interface TwoStep { token: string; methods: string[] }
type Answer = Session | { two_step: TwoStep };
const isSession = (a: Answer): a is Session => 'csrf_token' in a;

/** A passkey prompt cancelled or timed out says so in words, not as the browser's error. */
function passkeyError(error: unknown): string {
  if (error instanceof DOMException && (error.name === 'NotAllowedError' || error.name === 'AbortError'))
    return 'The passkey wasn’t used. Try again, or use another way.';
  return describe(error);
}

async function signInWithPasskey(token?: string): Promise<Session> {
  const asked = await api<{ options: string; token: string }>('/auth/login/passkey/options', 'POST', token ? { token } : {});
  const answer = await usePasskey(asked.options);
  return api<Session>('/auth/login/passkey', 'POST', { token: asked.token, answer });
}

// ---------------------------------------------------------------------------- signing in

export function SignIn({ onDone }: { onDone: (s: Session) => void }) {
  const [screen, setScreen] = useState<'password' | 'forgot'>('password');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [step, setStep] = useState<TwoStep | null>(null);
  const [busy, error, run, setError] = useAction();
  const done = (a: Answer) => (isSession(a) ? onDone(a) : setStep(a.two_step));

  if (step) return <SecondStep step={step} onDone={onDone} onBack={() => { setStep(null); setPassword(''); }} />;
  if (screen === 'forgot') return <Forgot email={email} onBack={() => setScreen('password')} />;
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => done(await api<Answer>('/auth/login', 'POST', { email, password })));
      }}>
        <h1><Ic name="mail" /> <span class="brand__accent">Inbox</span></h1>
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username webauthn" required />
        <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />
        {error && <Notice tone="error">{error}</Notice>}
        <Button variant="primary" type="submit" busy={busy}>Sign in</Button>
        {passkeysSupported() && (
          <Button onClick={() => { setError(null); void signInWithPasskey().then(onDone, (e: unknown) => setError(passkeyError(e))); }}>
            <Ic name="key" /> Sign in with a passkey
          </Button>
        )}
        <p class="hint"><a href="#" onClick={(e) => { e.preventDefault(); setScreen('forgot'); }}>Forgotten your password?</a></p>
      </form>
    </main>
  );
}

function SecondStep({ step, onDone, onBack }: { step: TwoStep; onDone: (s: Session) => void; onBack: () => void }) {
  const hasApp = step.methods.includes('authenticator');
  const hasKey = step.methods.includes('passkey') && passkeysSupported();
  const [recovery, setRecovery] = useState(!hasApp);
  const [code, setCode] = useState('');
  const [busy, error, run, setError] = useAction();
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => onDone(await api<Session>('/auth/login/code', 'POST', { token: step.token, code })));
      }}>
        <h1>Two-step sign-in</h1>
        {hasKey && (
          <Button variant={hasApp ? 'plain' : 'primary'} onClick={() => {
            setError(null);
            void signInWithPasskey(step.token).then(onDone, (e: unknown) => setError(passkeyError(e)));
          }}><Ic name="key" /> Use a passkey</Button>
        )}
        {recovery
          ? <Field label="A recovery code" value={code} onValue={setCode} autoComplete="off"
                   hint="One of the ten you saved when you turned on two-step sign-in. Each works once." />
          : <Field label="The code from your authenticator app" value={code} onValue={setCode}
                   autoComplete="one-time-code" />}
        {error && <Notice tone="error">{error}</Notice>}
        <Button variant="primary" type="submit" busy={busy} disabled={!code.trim()}>Sign in</Button>
        <p class="hint">
          {hasApp && (
            <><a href="#" onClick={(e) => { e.preventDefault(); setRecovery(!recovery); setCode(''); }}>
              {recovery ? 'Use the code from my app' : 'I can’t use my phone: use a recovery code'}
            </a> · </>
          )}
          <a href="#" onClick={(e) => { e.preventDefault(); onBack(); }}>Start again</a>
        </p>
      </form>
    </main>
  );
}

function Forgot({ email: typed, onBack }: { email: string; onBack: () => void }) {
  const [email, setEmail] = useState(typed);
  const [sent, setSent] = useState(false);
  const [busy, error, run] = useAction();
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { await api('/auth/forgot', 'POST', { email }); setSent(true); });
      }}>
        <h1>Forgotten your password?</h1>
        {sent ? (
          <>
            <p>If <b>{email}</b> signs in here, a link to choose a new password is on its way to its recovery address. It works for an hour.</p>
            <p class="muted">Nothing after a few minutes? Check the junk folder, or ask an owner of Inbox: they can see where your link goes.</p>
          </>
        ) : (
          <>
            <p class="muted">Enter the email you sign in with. We’ll send a link to choose a new password to your recovery address, outside Inbox.</p>
            <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
            {error && <Notice tone="error">{error}</Notice>}
            <Button variant="primary" type="submit" busy={busy}>Send the link</Button>
          </>
        )}
        <p class="hint"><a href="#" onClick={(e) => { e.preventDefault(); onBack(); }}>Back to sign in</a></p>
      </form>
    </main>
  );
}

// ---------------------------------------------------------------------------- a link by email

/** Which link page this address is, if any: /welcome#<token> or /reset-password#<token>. */
export function linkPage(path: string): 'invite' | 'reset' | null {
  if (path.endsWith('/welcome')) return 'invite';
  if (path.endsWith('/reset-password')) return 'reset';
  return null;
}

export function LinkPage({ purpose, onDone }: { purpose: 'invite' | 'reset'; onDone: (s: Session) => void }) {
  const token = location.hash.slice(1);
  const [who] = useLoad(() => api<{ name: string; email: string; business: string }>('/auth/link', 'POST', { purpose, token }), [token]);
  const [password, setPassword] = useState('');
  const [again, setAgain] = useState('');
  const [step, setStep] = useState<TwoStep | null>(null);
  const [busy, error, run, setError] = useAction();
  const finish = (s: Session) => { history.replaceState(null, '', location.pathname.replace(/\/(welcome|reset-password)$/, '/mail')); onDone(s); };
  if (step) return <SecondStep step={step} onDone={finish} onBack={() => location.assign(location.pathname.replace(/\/(welcome|reset-password)$/, '/'))} />;
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        if (password !== again) { setError('The two passwords aren’t the same.'); return; }
        void run(async () => {
          const answer = await api<Answer>('/auth/link/password', 'POST', { purpose, token, password });
          if (isSession(answer)) finish(answer); else setStep(answer.two_step);
        });
      }}>
        <h1>{purpose === 'invite' ? 'Welcome to Inbox' : 'Choose a new password'}</h1>
        {who.state === 'loading' && <p class="muted">Checking your link…</p>}
        {who.state === 'error' && <Notice tone="error">{who.error}</Notice>}
        {who.state === 'ready' && (
          <>
            {purpose === 'invite'
              ? <p>Hi {who.data.name || 'there'}. Your email address at {who.data.business} is <b>{who.data.email}</b>. Choose a password, and you’re in.</p>
              : <p>For <b>{who.data.email}</b>. You’ll be signed out everywhere else.</p>}
            <input type="email" value={who.data.email} autoComplete="username" hidden readOnly />
            <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="new-password" required
                   hint="At least 10 characters. A few words together is easy to remember and hard to guess." />
            <Field label="The same again" type="password" value={again} onValue={setAgain} autoComplete="new-password" required />
            {error && <Notice tone="error">{error}</Notice>}
            <Button variant="primary" type="submit" busy={busy}>{purpose === 'invite' ? 'Start using Inbox' : 'Save and sign in'}</Button>
            {purpose === 'invite' && <p class="hint">From now on, sign in with {who.data.email} and this password.</p>}
          </>
        )}
      </form>
    </main>
  );
}

// ---------------------------------------------------------------------------- My settings > Sign-in

interface Security {
  authenticator: { id: string; added_at: string; last_used_at: string | null } | null;
  passkeys: { id: string; name: string; added_at: string; last_used_at: string | null }[];
  recovery_codes_left: number;
  recovery_email: string;
  reset_goes_to: string | null;
}
type WithCodes = { status: Security; recovery_codes: string[] | null };

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : 'never');

export function SignInSettings() {
  const [loaded, reload] = useLoad(() => api<Security>('/me/security'), []);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [adding, setAdding] = useState<'app' | null>(null);
  const [busy, error, run] = useAction();
  const [done, setDone] = useState('');
  if (loaded.state === 'loading') return <p class="muted">Loading…</p>;
  if (loaded.state === 'error') return <Notice tone="error">{loaded.error}</Notice>;
  const s = loaded.data;
  const on = Boolean(s.authenticator || s.passkeys.length);
  const act = (work: () => Promise<WithCodes | Security>, said: string) => {
    setDone('');
    void run(async () => {
      const r = await work();
      if ('recovery_codes' in r && r.recovery_codes) setCodes(r.recovery_codes);
      reload();
      setDone(said);
    });
  };
  const addPasskey = () => act(async () => {
    const asked = await api<{ options: string; token: string }>('/me/security/passkeys/options', 'POST');
    let answer;
    try { answer = await createPasskey(asked.options); } catch (e) { throw new Error(passkeyError(e)); }
    const name = guessDevice();
    return api<WithCodes>('/me/security/passkeys', 'POST', { token: asked.token, answer, name });
  }, 'Passkey added.');

  return (
    <>
      <Password />
      <div class="card">
        <h2 class="card__title">Two-step sign-in</h2>
        <p class="muted">{on
          ? 'On: after your password, you also use your phone or a passkey. Someone who learns your password still can’t get in.'
          : 'Off. Add an authenticator app or a passkey, so a password alone isn’t enough to get into your mail.'}</p>
        <table class="table">
          <tbody>
            <tr>
              <td><b>Authenticator app</b><br /><span class="muted small">Google Authenticator, 1Password, Authy or similar: a new 6-digit code every 30 seconds.</span></td>
              <td class="muted small">{s.authenticator ? `Added ${day(s.authenticator.added_at)}` : ''}</td>
              <td class="table__actions">{s.authenticator
                ? <Button variant="danger" onClick={() => act(() => api<Security>(`/me/security/factors/${s.authenticator!.id}`, 'DELETE'), 'Authenticator app removed.')}>Remove</Button>
                : <Button onClick={() => setAdding('app')}>Set up</Button>}</td>
            </tr>
            {s.passkeys.map((k) => (
              <tr key={k.id}>
                <td><b><Ic name="key" /> {k.name}</b><br /><span class="muted small">Passkey · last used {day(k.last_used_at)}</span></td>
                <td class="muted small">Added {day(k.added_at)}</td>
                <td class="table__actions">
                  <Button onClick={() => { const name = prompt('Name this passkey', k.name); if (name?.trim()) act(() => api<Security>(`/me/security/factors/${k.id}`, 'PATCH', { name }), 'Renamed.'); }}>Rename</Button>
                  <Button variant="danger" onClick={() => act(() => api<Security>(`/me/security/factors/${k.id}`, 'DELETE'), 'Passkey removed.')}>Remove</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div class="row">
          {passkeysSupported() && <Button onClick={addPasskey} busy={busy}><Ic name="key" /> Add a passkey</Button>}
          {on && <Button onClick={() => act(() => api<WithCodes>('/me/security/recovery-codes', 'POST'), 'New recovery codes made.')}>New recovery codes</Button>}
        </div>
        {on && <p class="muted small">{s.recovery_codes_left} of 10 recovery codes left. Each one works once, for when you can’t use your phone or passkey.</p>}
        {!passkeysSupported() && <p class="muted small">This browser can’t make passkeys.</p>}
        {done && <Notice tone="success">{done}</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
      </div>
      <RecoveryAddress s={s} onSaved={reload} />
      {adding === 'app' && <AddAuthenticator onClose={(r) => { setAdding(null); if (r?.recovery_codes) setCodes(r.recovery_codes); reload(); if (r) setDone('Authenticator app added.'); }} />}
      {codes && <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />}
    </>
  );
}

function guessDevice(): string {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua)) return 'iPad';
  if (/Android/.test(ua)) return 'Android phone';
  if (/Mac OS X/.test(ua)) return 'Mac';
  if (/Windows/.test(ua)) return 'Windows computer';
  return '';
}

function Password() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [done, setDone] = useState(false);
  const [busy, error, run] = useAction();
  return (
    <form class="card form" onSubmit={(e) => {
      e.preventDefault();
      setDone(false);
      void run(async () => { await api('/auth/password', 'POST', { current_password: current, new_password: next }); setCurrent(''); setNext(''); setDone(true); });
    }}>
      <h2 class="card__title">Password</h2>
      <div class="form-grid">
        <Field label="Current password" type="password" value={current} onValue={setCurrent} autoComplete="current-password" required />
        <Field label="New password" type="password" value={next} onValue={setNext} autoComplete="new-password" required hint="At least 10 characters." />
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {done && <Notice tone="success">Password changed. You’ve been signed out everywhere else.</Notice>}
      <div><Button type="submit" busy={busy}>Change password</Button></div>
    </form>
  );
}

function RecoveryAddress({ s, onSaved }: { s: Security; onSaved: () => void }) {
  const [email, setEmail] = useState(s.recovery_email);
  const [done, setDone] = useState(false);
  const [busy, error, run] = useAction();
  return (
    <form class="card form" onSubmit={(e) => {
      e.preventDefault();
      setDone(false);
      void run(async () => { await api('/me/security/recovery-email', 'PUT', { email }); setDone(true); onSaved(); });
    }}>
      <h2 class="card__title">If you forget your password</h2>
      <p class="muted">{s.reset_goes_to
        ? <>A link to choose a new one goes to <b>{s.reset_goes_to}</b>.</>
        : 'There’s nowhere to send a reset link yet: add an address outside Inbox that you can always read.'}</p>
      <Field label="Recovery address" type="email" value={email} onValue={setEmail} autoComplete="email"
             hint="Outside Inbox, such as a personal address: you can’t read your Inbox mail when you can’t sign in." />
      {error && <Notice tone="error">{error}</Notice>}
      {done && <Notice tone="success">Saved.</Notice>}
      <div><Button type="submit" busy={busy}>Save</Button></div>
    </form>
  );
}

function AddAuthenticator({ onClose }: { onClose: (r: WithCodes | null) => void }) {
  const [offer] = useLoad(() => api<{ secret: string; grouped: string; qr_svg: string; token: string }>('/me/security/authenticator', 'POST'), []);
  const [code, setCode] = useState('');
  const [busy, error, run] = useAction();
  return (
    <Modal title="Set up an authenticator app" onClose={() => onClose(null)}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        if (offer.state !== 'ready') return;
        void run(async () => onClose(await api<WithCodes>('/me/security/authenticator/confirm', 'POST', { token: offer.data.token, code })));
      }}>
        <div class="ui-modal__body">
          {offer.state === 'error' && <Notice tone="error">{offer.error}</Notice>}
          {offer.state === 'ready' && (
            <>
              <p>1. In your authenticator app, add an account and scan this:</p>
              {/* The QR code is an SVG made on the server from the key; nothing else is in it. */}
              <div class="qr" dangerouslySetInnerHTML={{ __html: offer.data.qr_svg }} />
              <p class="muted small">Can’t scan? Choose to enter a setup key in the app, and copy this whole key:</p>
              <SetupKey shown={offer.data.grouped} secret={offer.data.secret} />
              <p>2. Type the 6-digit code it shows:</p>
              <Field label="Code" value={code} onValue={setCode} autoComplete="one-time-code" required />
            </>
          )}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Turn it on</Button></div>
      </form>
    </Modal>
  );
}

/** The setup key, picked whole with one click and copied whole: a part of it, such as one group
 * of four from a double-click, is a key apps reject as too short. */
function SetupKey({ shown, secret }: { shown: string; secret: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span class="copy setup-key">
      <code class="setup-key__value" onCopy={(e) => { e.preventDefault(); e.clipboardData?.setData('text/plain', secret); }}>{shown}</code>
      <button type="button" class="copy__button" onClick={() => {
        void navigator.clipboard?.writeText(secret).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
      }}>{copied ? 'Copied' : 'Copy'}</button>
    </span>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [kept, setKept] = useState(false);
  const [copied, setCopied] = useState(false);
  return (
    <Modal title="Save your recovery codes" onClose={() => kept && onDone()}>
      <div class="ui-modal__body">
        <p>If you lose your phone or passkey, each of these signs you in once. Keep them somewhere safe, such as a password manager or printed out. They won’t be shown again.</p>
        <ol class="recovery-codes">{codes.map((c) => <li key={c}><code>{c}</code></li>)}</ol>
        <Button onClick={() => { void navigator.clipboard?.writeText(codes.join('\n')).then(() => setCopied(true)); }}>{copied ? 'Copied' : 'Copy all'}</Button>
        <label class="check"><input type="checkbox" checked={kept} onChange={(e) => setKept(e.currentTarget.checked)} /> I’ve saved them</label>
      </div>
      <div class="ui-modal__foot"><Button variant="primary" disabled={!kept} onClick={onDone}>Done</Button></div>
    </Modal>
  );
}
