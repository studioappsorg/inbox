/**
 * Passwords (design: docs/Notes-and-Passwords-Design.md §2). A password vault, kept by Vaultwarden
 * beside the mail server and used with Bitwarden's apps: they fill in passwords on websites and in
 * apps. Everything in it is encrypted on your own device with your master password, so the server
 * only ever holds scrambled data.
 *
 * This page gets you going: make your vault, turn on two-step sign-in, and install the apps. The
 * vault itself is in the apps, or the web vault at <Inbox's address>/passwords.
 */

import { Ic } from '../icons';
import { Button, Card, Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api } from '../api';
import { navigate, usePath } from '../router';
import { useSession } from '../session';
import { useLoad } from '../ui';
import { Screen } from './Shell';

interface Mine { installed: boolean; enabled: boolean; for_me: boolean; email: string; server: string }

export function PasswordsScreen() {
  const path = usePath();
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  const [mine] = useLoad(() => api<Mine>('/me/passwords'), []);
  const [copied, setCopied] = useState(false);
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); setCopied(true); } catch { /* the address is on the page to copy */ }
  };
  const body = (() => {
    if (mine.state === 'error') return <Notice tone="error">{mine.error}</Notice>;
    if (mine.state !== 'ready') return null;
    const m = mine.data;
    if (!m.installed) return <Notice>Passwords isn't installed on this server yet.</Notice>;
    if (!m.enabled || !m.for_me) {
      return (
        <Card title="Passwords">
          <p>Passwords isn't turned on for you yet.</p>
          {owner
            ? <div class="actions"><Button variant="primary" onClick={() => navigate('/settings/passwords')}>Turn it on in Settings</Button></div>
            : <p class="muted">Ask an owner to turn it on for you.</p>}
        </Card>
      );
    }
    const web = `${m.server}/`;
    return (
      <div class="vault">
        <Card title="A password vault only you can open">
          <p>Keep every password, card and secure note in one place, and let your phone and browser fill them in.
            They're encrypted on your own device with your <strong>master password</strong> before they're saved, so
            nobody else can read them: not the business owner, not whoever runs the server, and not anyone who copies it.</p>
        </Card>

        <Card title="1. Make your vault">
          <ol class="vault__steps">
            <li>Open the web vault and choose <strong>Create account</strong> with your Inbox address, <strong>{m.email}</strong>.</li>
            <li>A confirmation email arrives here in Mail. Open its link to carry on.</li>
            <li>Choose a <strong>master password</strong>: long, and used nowhere else. A few unrelated words together works well.</li>
          </ol>
          <Notice tone="warning">Nobody can reset a master password: not the owner, not support. Write it down and keep
            it somewhere safe, or set up an emergency contact in the vault (Settings › Emergency access).</Notice>
          <div class="actions"><a class="btn btn--primary" href={web} target="_blank" rel="noopener">Open the web vault</a></div>
        </Card>

        <Card title="2. Turn on two-step sign-in">
          <p>So a stolen master password alone isn't enough. In the web vault: <strong>Settings › Security › Two-step
            login</strong>, then choose an authenticator app, or a passkey or security key.</p>
          <p class="muted small">While you're there, under <strong>Settings › Security › Keys</strong>, choose
            <strong> Argon2id</strong>: it makes your master password much harder to guess from a stolen copy.</p>
        </Card>

        <Card title="3. Get the apps">
          <p>Install <strong>Bitwarden</strong> on your phone (App Store or Google Play) and in your browser (Chrome,
            Safari, Firefox or Edge). Before you sign in, choose <strong>Self-hosted</strong> (on the sign-in screen,
            under <em>Logging in on</em>) and enter this server address:</p>
          <div class="vault__address">
            <input readOnly value={m.server} aria-label="Server address" onFocus={(e) => e.currentTarget.select()} />
            <Button onClick={() => void copy(m.server)}>{copied ? <><Ic name="check" /> Copied</> : 'Copy'}</Button>
          </div>
          <p class="muted small">The apps come from Bitwarden through the app stores, so the code that opens your vault
            never comes from this server: the safest way to use it. Get them at{' '}
            <a href="https://bitwarden.com/download/" target="_blank" rel="noopener">bitwarden.com/download</a>.</p>
        </Card>
      </div>
    );
  })();
  return <Screen path={path}>{body}</Screen>;
}

interface PasswordsSettings { enabled: boolean; who: 'everyone' | 'chosen'; people: string[]; installed: boolean; address: string }
interface Person { email: string; name: string; team: boolean }

/** Settings › Passwords: on or off, and for whom. */
export function PasswordsSettingsPage() {
  const [view, reload] = useLoad(() => api<PasswordsSettings>('/settings/passwords'), []);
  const [people] = useLoad(() => api<{ data: Person[] }>('/calendar/people'), []);
  const { session } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [local, setLocal] = useState<PasswordsSettings | null>(null);
  if (view.state === 'error') return <Notice tone="error">{view.error}</Notice>;
  if (view.state !== 'ready') return null;
  const v = local ?? view.data;
  const save = async (next: Partial<PasswordsSettings>) => {
    const wanted = { ...v, ...next };
    setLocal(wanted); // shown at once; the server's answer follows
    setBusy(true);
    setError(null);
    try {
      setLocal(await api<PasswordsSettings>('/settings/passwords', 'PUT', { enabled: wanted.enabled, who: wanted.who, people: wanted.people }));
      reload();
    } catch (e) {
      setLocal(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const everyone = (people.state === 'ready' ? people.data.data : []).filter((p) => !p.team);
  const me = session.mailbox?.address?.toLowerCase();
  return (
    <Card title="Passwords">
      <p class="muted">A password vault for each person, used with Bitwarden's apps, which fill in passwords on
        websites and in apps. Everything in a vault is encrypted on the person's own device: the server, and so
        you, can't read it. Only people with a mailbox here can make one.</p>
      {!v.installed && <Notice tone="warning">Passwords isn't installed on this server.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      <label class="check"><input type="checkbox" checked={v.enabled} disabled={busy || !v.installed}
                                   onChange={(e) => void save({ enabled: e.currentTarget.checked })} /> Turn on Passwords</label>
      {v.enabled && (
        <>
          <fieldset class="vault__who">
            <legend>Who can use it</legend>
            <label class="check"><input type="radio" name="who" checked={v.who === 'everyone'} disabled={busy}
                                        onChange={() => void save({ who: 'everyone' })} /> Everyone with a mailbox here</label>
            <label class="check"><input type="radio" name="who" checked={v.who === 'chosen'} disabled={busy}
                                        onChange={() => void save({ who: 'chosen', people: v.people.length ? v.people : me ? [me] : [] })} /> Only the people I choose</label>
          </fieldset>
          {v.who === 'chosen' && (
            <ul class="vault__people">
              {me && <li><label class="check"><input type="checkbox" checked={v.people.includes(me)} disabled={busy}
                                                     onChange={(e) => void save({ people: e.currentTarget.checked ? [...v.people, me] : v.people.filter((x) => x !== me) })} /> Me ({me})</label></li>}
              {everyone.map((p) => (
                <li key={p.email}>
                  <label class="check"><input type="checkbox" checked={v.people.includes(p.email.toLowerCase())} disabled={busy}
                                              onChange={(e) => {
                                                const email = p.email.toLowerCase();
                                                void save({ people: e.currentTarget.checked ? [...v.people, email] : v.people.filter((x) => x !== email) });
                                              }} /> {p.name} <span class="muted">({p.email})</span></label>
                </li>
              ))}
            </ul>
          )}
          <p class="small">The apps use this server address: <strong>{v.address}</strong></p>
          <p class="muted small">Turning it off stops the vault for everyone until it's on again; nothing in it is deleted.</p>
        </>
      )}
    </Card>
  );
}
