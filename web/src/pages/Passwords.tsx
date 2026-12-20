/**
 * Passwords (design: docs/Notes-and-Passwords-Design.md §2, docs/Passwords-Sign-in-Design.md). A
 * password vault, kept by Vaultwarden beside the mail server and used with Bitwarden's apps: they
 * fill in passwords on websites and in apps. Everything in it is encrypted on your own device with
 * your master password, so the server only ever holds scrambled data.
 *
 * The vault is right here: Bitwarden's web vault, signed in with Inbox (no second account), so all
 * a person does is choose their master password the first time and type it after that. The apps
 * and two-step sign-in are in a window beside it.
 */

import { Ic } from '../icons';
import { Button, Card, Modal, Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api } from '../api';
import { navigate, usePath } from '../router';
import { useSession } from '../session';
import { useLoad } from '../ui';
import { Screen } from './Shell';

interface Mine { installed: boolean; enabled: boolean; for_me: boolean; email: string; server: string; identifier: string }

export function PasswordsScreen() {
  const path = usePath();
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  const [mine] = useLoad(() => api<Mine>('/me/passwords'), []);
  const [apps, setApps] = useState(false);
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
    // Straight into signing in with Inbox: the web vault starts it when given the identifier.
    const vault = `${m.server}/#/sso?identifier=${encodeURIComponent(m.identifier)}`;
    return (
      <div class="vault-frame">
        <div class="vault-frame__bar">
          <p class="vault-frame__note"><Ic name="lock" /> Only your <strong>master password</strong> opens your vault.
            Nobody can reset it, so keep it somewhere safe.</p>
          <Button onClick={() => setApps(true)}>Apps and two-step sign-in</Button>
          <a class="btn" href={vault} target="_blank" rel="noopener">Open in a new tab</a>
        </div>
        <iframe class="vault-frame__vault" src={vault} title="Your password vault"
                allow="clipboard-read; clipboard-write; publickey-credentials-get; publickey-credentials-create" />
        {apps && <AppsWindow mine={m} onClose={() => setApps(false)} />}
      </div>
    );
  })();
  return <Screen path={path}>{body}</Screen>;
}

/** The Bitwarden apps, and the things worth doing once in the vault. */
function AppsWindow({ mine, onClose }: { mine: Mine; onClose: () => void }) {
  const [copied, setCopied] = useState('');
  const copy = async (what: string, text: string) => {
    try { await navigator.clipboard.writeText(text); setCopied(what); } catch { /* it's on the page to copy */ }
  };
  return (
    <Modal title="Apps and two-step sign-in" onClose={onClose}>
      <div class="vault">
        <h3>Get the apps</h3>
        <p>Install <strong>Bitwarden</strong> on your phone (App Store or Google Play) and in your browser, from{' '}
          <a href="https://bitwarden.com/download/" target="_blank" rel="noopener">bitwarden.com/download</a>.
          They fill in your passwords for you.</p>
        <ol class="vault__steps">
          <li>On the sign-in screen, under <em>Logging in on</em>, choose <strong>Self-hosted</strong> and enter this
            server address:
            <div class="vault__address">
              <input readOnly value={mine.server} aria-label="Server address" onFocus={(e) => e.currentTarget.select()} />
              <Button onClick={() => void copy('server', mine.server)}>{copied === 'server' ? <><Ic name="check" /> Copied</> : 'Copy'}</Button>
            </div>
          </li>
          <li>Enter your Inbox address, <strong>{mine.email}</strong>, and choose <strong>Use single sign-on</strong>.
            A browser window signs you in with Inbox. If the app asks for an identifier, it's
            <div class="vault__address">
              <input readOnly value={mine.identifier} aria-label="Identifier" onFocus={(e) => e.currentTarget.select()} />
              <Button onClick={() => void copy('id', mine.identifier)}>{copied === 'id' ? <><Ic name="check" /> Copied</> : 'Copy'}</Button>
            </div>
          </li>
          <li>Unlock with your master password, the same one as here.</li>
        </ol>
        <h3>Turn on two-step sign-in</h3>
        <p>So a stolen master password alone isn't enough. In your vault: <strong>Settings › Security › Two-step
          login</strong>, then choose an authenticator app, or a passkey or security key.</p>
        <h3>If you forget your master password</h3>
        <p>Nobody can reset it: not an owner, and not whoever runs the server. Set up an emergency contact in your
          vault (<strong>Settings › Emergency access</strong>) who can get in if you can't.</p>
      </div>
    </Modal>
  );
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
        you, can't read it. People open their vault in Inbox under Passwords, signed in with Inbox: there's no
        second account to make, only a master password to choose.</p>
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
          <p class="small">The apps use this server address: <strong>{v.address}</strong>, and sign in with
            Inbox: <strong>Use single sign-on</strong>, with their Inbox address.</p>
          <p class="muted small">Turning it off stops the vault for everyone until it's on again; nothing in it is deleted.</p>
        </>
      )}
    </Card>
  );
}
