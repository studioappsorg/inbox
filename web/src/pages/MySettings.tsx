/** My settings: signature, the name on each address, out-of-office, rules and forwarding, and phones. Everyone has these, owner or not. */

import { Button, Card, Checkbox, CopyText, EmptyState, Field, Modal, Notice, PageHeader, Select, Tabs, TextArea, formatDate } from '@studioapps/ui';
import { useRef, useState } from 'preact/hooks';
import { api, type Device, type Domain, type MyAddresses, type MyBox, type NewDevice, type Prefs, type Rule, type ServerSettings } from '../api';
import { RichEditor } from '../editor';
import { HUB } from '../router';
import { installed, useInstall } from '../phone';
import { useSession } from '../session';
import { useAction, useLoad } from '../ui';
import { REMINDERS, reminderText, showHour } from '../calendar/dates';
import { useCalendarPrefs } from './Calendar';
import { Notifications } from './Notifications';
import { Privacy } from './Privacy';
import { SignInSettings } from './SignIn';
import { DnsTable } from './Settings';

export function MySettings({ address }: { address: string }) {
  const { session } = useSession();
  const [prefs, reload] = useLoad(() => api<Prefs>('/me/prefs'), []);
  const [mine] = useLoad(() => api<MyAddresses>('/me/addresses'), []);
  // Addresses: for people an Owner lets add their own (or who still have some they added).
  const ownAddresses =
    mine.state === 'ready' &&
    (mine.data.limits.addresses > 0 || mine.data.limits.domains > 0 || mine.data.added.length > 0 || mine.data.domains.length > 0);
  if (!session.mailbox) {
    return <EmptyState title="No mailbox yet"><p>Once your mailbox is made, its settings are here.</p></EmptyState>;
  }
  return (
    <>
      <PageHeader title="My settings" intro={session.mailbox.address} />
      {prefs.state === 'error' && <Notice tone="error">{prefs.error}</Notice>}
      {prefs.state === 'ready' && mine.state !== 'loading' && (
        <Tabs label="My settings" address={address} tabs={[
          ['/me/signature', 'Signature', () => <Signature prefs={prefs.data} onSaved={reload} />],
          ...(ownAddresses ? [['/me/addresses', 'Addresses', () => <OwnAddresses />] as Parameters<typeof Tabs>[0]['tabs'][number]] : []),
          ['/me/names', 'Names', () => <SenderNames />],
          ['/me/away', 'Out of office', () => <Away prefs={prefs.data} onSaved={reload} />],
          ['/me/rules', 'Rules & forwarding', () => <RulesAndForwarding prefs={prefs.data} onSaved={reload} />],
          ['/me/calendar', 'Calendar', () => <CalendarPrefs />],
          ...(HUB ? [] : [
            ['/me/notifications', 'Notifications', () => <Notifications />] as Parameters<typeof Tabs>[0]['tabs'][number],
          ]),
          ['/me/phones', 'Phones & apps', () => <Phones server={prefs.data.server} />],
          ['/me/privacy', 'Privacy', () => <Privacy />],
          ...(HUB ? [] : [
            ['/me/account', 'Account', () => <SignInSettings />] as Parameters<typeof Tabs>[0]['tabs'][number],
          ]),
        ]} />
      )}
    </>
  );
}

function useSave(prefs: Prefs, onSaved: () => void) {
  const [busy, error, run] = useAction();
  const [done, setDone] = useState(false);
  const save = (change: Partial<Prefs>) =>
    run(async () => {
      setDone(false);
      await api('/me/prefs', 'PUT', {
        signature: prefs.signature, out_of_office: prefs.out_of_office, rules: prefs.rules, ...change,
      });
      setDone(true);
      onSaved();
    });
  return { busy, error, done, save };
}

/** The usual signature, and one of its own (or none) for any address you send from. */
function Signature({ prefs, onSaved }: { prefs: Prefs; onSaved: () => void }) {
  const [boxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const [address, setAddress] = useState('');
  const addresses = boxes.state === 'ready'
    ? boxes.data.data.flatMap((b) => (b.addresses.length ? b.addresses : [b.address]).map((a) => [a, b.shared] as const))
    : [];
  const note = (a: string) => {
    const own = prefs.signatures[a.toLowerCase()];
    return own === undefined ? 'usual signature' : own ? 'its own' : 'no signature';
  };
  return (
    <Card title="Signature">
      <div class="form">
        <p class="muted">Added under new messages and replies. Add your logo, links to your website or social pages,
          and pictures: click a picture to change its size, link it or remove it.</p>
        {addresses.length > 0 && (
          <Select label="Signature for" value={address} onValue={setAddress}
                  options={[['', 'Every address (your usual signature)'], ...addresses.map(([a, shared]): [string, string] => [a, `${a}${shared ? ' (shared)' : ''}: ${note(a)}`])]} />
        )}
        <SignatureFor key={address} address={address} prefs={prefs} onSaved={onSaved} />
      </div>
    </Card>
  );
}

type Which = 'usual' | 'own' | 'none';

function SignatureFor({ address, prefs, onSaved }: { address: string; prefs: Prefs; onSaved: () => void }) {
  const editor = useRef<HTMLDivElement>(null);
  const kept = address ? prefs.signatures[address.toLowerCase()] : undefined;
  const [which, setWhich] = useState<Which>(kept === undefined ? 'usual' : kept ? 'own' : 'none');
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const usual = useSave(prefs, onSaved);
  const [busy, error, run] = useAction();
  const html = () => {
    const box = editor.current;
    if (!box) return '';
    const empty = !box.innerText.trim() && !box.querySelector('img');
    return empty ? '' : box.innerHTML;
  };
  const save = () => {
    if (!address) return void usual.save({ signature: html() });
    const own = which === 'own' ? html() : '';
    if (which === 'own' && !own) return setProblem('Write the signature first, or choose No signature.');
    void run(async () => {
      setDone(false);
      await api('/me/signatures', 'PUT', { address, signature: which === 'usual' ? null : own });
      setDone(true);
      onSaved();
    });
  };
  const failed = problem || error || usual.error;
  return (
    <form class="form" onSubmit={(e) => { e.preventDefault(); save(); }}>
      {address && (
        <div class="segmented" role="group" aria-label={`Signature for ${address}`}>
          {([['usual', 'Usual signature'], ['own', 'Its own'], ['none', 'No signature']] as Array<[Which, string]>).map(([w, words]) => (
            <button key={w} type="button" class={which === w ? 'is-active' : ''} aria-pressed={which === w}
                    onClick={() => { setWhich(w); setDone(false); setProblem(null); }}>{words}</button>
          ))}
        </div>
      )}
      {(!address || which === 'own') && (
        <RichEditor editor={editor} label={address ? `Signature for ${address}` : 'Your signature'} initial={address ? kept || prefs.signature : prefs.signature}
                    maxPictureWidth={800} class="signature-editor" onChange={() => { setProblem(null); setDone(false); }} onError={setProblem} />
      )}
      {failed && <Notice tone="error">{failed}</Notice>}
      {(done || (!address && usual.done)) && <Notice tone="success">Saved.</Notice>}
      <div class="actions"><Button variant="primary" type="submit" busy={busy || usual.busy}>Save</Button></div>
    </form>
  );
}

/** My addresses and domains: the ones an Owner gave me, and the ones I add myself within the limits
 * an Owner set (own_addresses.py). */
function OwnAddresses() {
  const [mine, reload] = useLoad(() => api<MyAddresses>('/me/addresses'), []);
  const [adding, setAdding] = useState<'address' | 'domain' | null>(null);
  const [changing, setChanging] = useState<string | null>(null);
  const [dnsFor, setDnsFor] = useState<Domain | null>(null);
  const [busy, error, run] = useAction();
  if (mine.state === 'error') return <Notice tone="error">{mine.error}</Notice>;
  if (mine.state !== 'ready') return null;
  const m = mine.data;
  const left = { addresses: Math.max(0, m.limits.addresses - m.used.addresses), domains: Math.max(0, m.limits.domains - m.used.domains) };
  const remove = (path: string) => run(async () => { await api(path, 'DELETE'); reload(); });
  return (
    <>
      <Card title="Your addresses">
        <table class="table">
          <thead><tr><th>Address</th><th /><th /></tr></thead>
          <tbody>
            <tr><td><strong>{m.address}</strong></td><td class="muted small">Your mailbox</td><td /></tr>
            {m.other_addresses.map((a) => <tr key={a}><td>{a}</td><td class="muted small">Also arrives here</td><td /></tr>)}
            {m.added.map((a) => (
              <tr key={a}><td>{a}</td><td class="muted small">Added by you</td>
                <td class="table__actions">
                  <Button onClick={() => setChanging(a)}>Change</Button>
                  <Button busy={busy} onClick={() => void remove(`/me/addresses/${encodeURIComponent(a)}`)}>Remove</Button>
                </td></tr>
            ))}
          </tbody>
        </table>
        <p class="muted">{m.limits.addresses
          ? `You can add ${left.addresses === 1 ? '1 more address' : `${left.addresses} more addresses`} (of ${m.limits.addresses}).`
          : 'An Owner can let you add more addresses.'}</p>
        {left.addresses > 0 && <div class="actions"><Button variant="primary" onClick={() => setAdding('address')}>Add an address</Button></div>}
      </Card>
      {(m.limits.domains > 0 || m.domains.length > 0) && (
        <Card title="Your domains">
          <p class="muted">A domain of your own, like a business of yours. Once its DNS records are right, mail to addresses
            you add on it arrives here. Only you can have addresses on it.</p>
          {m.domains.length > 0 && (
            <table class="table">
              <thead><tr><th>Domain</th><th /></tr></thead>
              <tbody>
                {m.domains.map((d) => (
                  <tr key={d.id}><td><strong>{d.name}</strong><br /><span class="muted">{d.used_by === 1 ? '1 address' : `${d.used_by} addresses`}</span></td>
                    <td class="table__actions">
                      <Button onClick={() => setDnsFor(d)}>DNS</Button>
                      <Button busy={busy} onClick={() => void remove(`/me/domains/${d.id}`)}>Remove</Button>
                    </td></tr>
                ))}
              </tbody>
            </table>
          )}
          <p class="muted">{`You can add ${left.domains === 1 ? '1 more domain' : `${left.domains} more domains`} (of ${m.limits.domains}).`}</p>
          {left.domains > 0 && <div class="actions"><Button onClick={() => setAdding('domain')}>Add a domain</Button></div>}
        </Card>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {adding === 'address' && <AddOwnAddress mine={m} onClose={(done) => { setAdding(null); if (done) reload(); }} />}
      {changing && <AddOwnAddress mine={m} old={changing} onClose={(done) => { setChanging(null); if (done) reload(); }} />}
      {adding === 'domain' && <AddOwnDomain onClose={(added) => { setAdding(null); if (added) { reload(); setDnsFor(added); } }} />}
      {dnsFor && (
        <Modal title={`DNS for ${dnsFor.name}`} intro="Add these where the domain's DNS is looked after." onClose={() => setDnsFor(null)}>
          <div class="ui-modal__body"><DnsTable domainId={dnsFor.id} /></div>
        </Modal>
      )}
    </>
  );
}

/** Add an address, or change `old` (one the person added) to another. */
function AddOwnAddress({ mine, old, onClose }: { mine: MyAddresses; old?: string; onClose: (done: boolean) => void }) {
  const choices = [...mine.business_domains, ...mine.domains.map((d) => d.name)];
  const [oldLocal, oldDomain] = old ? old.split('@') : ['', ''];
  const [local, setLocal] = useState(oldLocal);
  const [domain, setDomain] = useState(old && choices.includes(oldDomain) ? oldDomain : (choices[0] ?? ''));
  const [busy, error, run] = useAction();
  const verb = old ? 'Change to' : 'Add';
  return (
    <Modal title={old ? `Change ${old}` : 'Add an address'}
           intro={old ? 'Mail to the old address stops arriving once it\'s changed.' : 'It arrives in your mailbox, and you can send from it.'}
           onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => {
        if (old) await api(`/me/addresses/${encodeURIComponent(old)}`, 'PUT', { address: local, domain });
        else await api('/me/addresses', 'POST', { address: local, domain });
        onClose(true);
      }); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <div class="form-grid">
            <label class="field"><span>Address</span>
              <input value={local} required maxLength={64} autoFocus placeholder="sales" onInput={(e) => setLocal(e.currentTarget.value.trim().toLowerCase())} /></label>
            <Select label="Domain" value={domain} onValue={setDomain} options={choices.map((c) => [c, `@${c}`] as [string, string])} />
          </div>
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy} disabled={!!old && `${local}@${domain}` === old}>{verb} {local ? `${local}@${domain}` : 'it'}</Button></div>
      </form>
    </Modal>
  );
}

function AddOwnDomain({ onClose }: { onClose: (added: Domain | null) => void }) {
  const [name, setName] = useState('');
  const [busy, error, run] = useAction();
  return (
    <Modal title="Add a domain" intro="One you own. You'll be shown the DNS records it needs next." onClose={() => onClose(null)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => {
        const done = await api<MyAddresses & { domain: Domain }>('/me/domains', 'POST', { name }); onClose(done.domain);
      }); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>Domain</span>
            <input value={name} required maxLength={253} autoFocus placeholder="mybusiness.com" onInput={(e) => setName(e.currentTarget.value.trim().toLowerCase())} /></label>
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Add the domain</Button></div>
      </form>
    </Modal>
  );
}

/** The name people see on mail from each address: one per address, even on other domains. */
function SenderNames() {
  const { session } = useSession();
  const [boxes, reload] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const [editing, setEditing] = useState<{ box: MyBox; address: string } | null>(null);
  const owner = session.user.role === 'owner';
  const rows = boxes.state === 'ready'
    ? boxes.data.data.flatMap((b) => (b.addresses.length ? b.addresses : [b.address]).map((a) => ({ box: b, address: a })))
    : [];
  return (
    <Card title="The name people see">
      <p class="muted">The name shown beside your address on mail you send. Each address can have its own, such as
        a business name on another domain. Click one to change it.</p>
      {boxes.state === 'error' && <Notice tone="error">{boxes.error}</Notice>}
      {rows.length > 0 && (
        <table class="table table--click">
          <thead><tr><th>Address</th><th>Name people see</th><th /></tr></thead>
          <tbody>
            {rows.map(({ box, address }) => {
              const can = !box.shared || owner;
              return (
                <tr key={`${box.id}|${address}`} tabIndex={can ? 0 : undefined}
                    onClick={() => can && setEditing({ box, address })}
                    onKeyDown={(e) => { if (can && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); setEditing({ box, address }); } }}>
                  <td>{address}</td>
                  <td>{box.sender_names?.[address] ?? ''}</td>
                  <td class="muted small">{box.shared ? (can ? 'Shared mailbox' : 'Shared: an Owner changes this') : ''}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {editing && <EditSenderName box={editing.box} address={editing.address}
                                  usual={editing.box.shared ? editing.box.name || editing.box.address : session.user.name}
                                  onClose={(saved) => { setEditing(null); if (saved) reload(); }} />}
    </Card>
  );
}

function EditSenderName({ box, address, usual, onClose }: {
  box: MyBox; address: string; usual: string; onClose: (saved: boolean) => void;
}) {
  const [name, setName] = useState(box.sender_names?.[address] ?? usual);
  const [busy, error, run] = useAction();
  const save = (value: string) => run(async () => {
    await api(`/mail/${box.id}/sender-names`, 'PUT', { address, name: value });
    onClose(true);
  });
  return (
    <Modal title={`Name for ${address}`} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(name); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>Name people see</span>
            <input value={name} maxLength={100} autoFocus placeholder={usual} onInput={(e) => setName(e.currentTarget.value)} /></label>
          <p class="muted small">Mail from {address} will show <strong>{name.trim() || usual} &lt;{address}&gt;</strong>.</p>
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
          {name.trim() !== usual && <Button onClick={() => void save('')}>Use {usual}</Button>}
        </div>
      </form>
    </Modal>
  );
}

function Away({ prefs, onSaved }: { prefs: Prefs; onSaved: () => void }) {
  const [away, setAway] = useState(prefs.out_of_office);
  const { busy, error, done, save } = useSave(prefs, onSaved);
  return (
    <Card title="Out of office">
      <form class="form" onSubmit={(e) => { e.preventDefault(); void save({ out_of_office: { ...away, start: away.start || null, end: away.end || null } }); }}>
        <Checkbox label="Send an automatic reply" checked={away.enabled} onChecked={(v) => setAway({ ...away, enabled: v })} />
        <Field label="Subject" value={away.subject} onValue={(v) => setAway({ ...away, subject: v })} />
        <TextArea label="Message" value={away.message} onValue={(v) => setAway({ ...away, message: v })} rows={5}
                  placeholder="I'm away until Monday 6 January. For anything urgent, email info@…" />
        <div class="form-grid">
          <label class="field"><span>First day (optional)</span><input type="date" value={away.start ?? ''} onInput={(e) => setAway({ ...away, start: e.currentTarget.value })} /></label>
          <label class="field"><span>Last day (optional)</span><input type="date" value={away.end ?? ''} onInput={(e) => setAway({ ...away, end: e.currentTarget.value })} /></label>
        </div>
        {error && <Notice tone="error">{error}</Notice>}
        {done && <Notice tone="success">{away.enabled ? 'Saved. Your automatic reply is on.' : 'Saved. No automatic reply.'}</Notice>}
        <div class="actions"><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
      </form>
    </Card>
  );
}

const FIELDS: Array<[string, string]> = [['from', "It's from"], ['to', "It's to"], ['subject', 'The subject has']];
const ACTIONS: Array<[string, string]> = [
  ['move', 'Move it to the folder'], ['label', 'Label it'], ['read', 'Mark it read'], ['star', 'Star it'], ['forward', 'Forward it to'], ['delete', 'Delete it'],
];
const NEW_FOLDER = '__new__';

function RulesAndForwarding({ prefs, onSaved }: { prefs: Prefs; onSaved: () => void }) {
  return (
    <>
      <ForwardAll prefs={prefs} onSaved={onSaved} />
      <Rules prefs={prefs} onSaved={onSaved} />
    </>
  );
}

/** Every new message, to another address. For only some of it, a rule does it (below). */
function ForwardAll({ prefs, onSaved }: { prefs: Prefs; onSaved: () => void }) {
  const [all, setAll] = useState(prefs.forwarding);
  const { busy, error, done, save } = useSave(prefs, onSaved);
  const saved = prefs.forwarding;
  return (
    <Card title="Forward all my mail">
      <form class="form" onSubmit={(e) => { e.preventDefault(); void save({ forwarding: { ...all, to: all.to.trim() } }); }}>
        <Checkbox label="Forward every new email to another address" checked={all.enabled} onChecked={(v) => setAll({ ...all, enabled: v })} />
        {all.enabled && (
          <>
            <Field label="Forward to" type="email" value={all.to} onValue={(v) => setAll({ ...all, to: v })} placeholder="you@gmail.com" required
                   hint="Check it carefully: whoever has this address gets all your mail." />
            <Checkbox label="Keep a copy in Inbox" checked={all.keep} onChecked={(v) => setAll({ ...all, keep: v })} />
          </>
        )}
        {!all.enabled && <p class="muted">To forward only some emails, add a rule below and choose “Forward it to”.</p>}
        {error && <Notice tone="error">{error}</Notice>}
        {done && !error && <Notice tone="success">{saved.enabled ? `Saved. New mail is forwarded to ${saved.to}.` : 'Saved. Your mail isn’t being forwarded.'}</Notice>}
        <div class="actions"><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
      </form>
    </Card>
  );
}

function Rules({ prefs, onSaved }: { prefs: Prefs; onSaved: () => void }) {
  const [rules, setRules] = useState<Rule[]>(prefs.rules.map((r) => ({ ...r, label: r.label ?? '', to: r.to ?? '' })));
  const [typing, setTyping] = useState<Set<number>>(new Set());
  const [boxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const mine = boxes.state === 'ready' ? boxes.data.data.find((b) => !b.shared) ?? null : null;
  const { busy, error, done, save } = useSave(prefs, onSaved);
  const set = (n: number, change: Partial<Rule>) => setRules(rules.map((r, i) => (i === n ? { ...r, ...change } : r)));
  const folders = (mine?.folders ?? []).filter((f) => f.role !== 'drafts' && f.role !== 'sent');
  const folderOptions = (current: string): Array<[string, string]> => {
    const list: Array<[string, string]> = folders.map((f) => [f.path, f.label]);
    if (current && !list.some(([path]) => path === current)) list.push([current, `${current.split('/').join(' › ')} (made when mail first goes there)`]);
    return [['', 'Choose a folder…'], ...list, [NEW_FOLDER, 'A new folder…']];
  };
  const labels = mine?.labels ?? [];
  const actions = ACTIONS.filter(([a]) => a !== 'label' || labels.length > 0 || rules.some((r) => r.action === 'label'));
  return (
    <Card title="Rules">
      <form class="form" onSubmit={(e) => { e.preventDefault(); void save({ rules: rules.filter((r) => r.contains.trim()) }); }}>
        {rules.length === 0 && <p class="muted">No rules yet. Rules sort mail as it arrives, on your phone too.</p>}
        {boxes.state === 'error' && <Notice tone="error">Your folders couldn't be loaded: {boxes.error}</Notice>}
        {rules.map((r, n) => (
          <fieldset key={n} class="rule">
            <legend>Rule {n + 1}</legend>
            <div class="rule__row">
              <Select label="When" value={r.field} options={FIELDS} onValue={(v) => set(n, { field: v as Rule['field'] })} />
              <Field label="the words" value={r.contains} onValue={(v) => set(n, { contains: v })} placeholder="e.g. invoice" />
              <Select label="then" value={r.action} options={actions} onValue={(v) => set(n, { action: v as Rule['action'] })} />
              {r.action === 'move' && (typing.has(n)
                ? <Field label="New folder" value={r.folder} onValue={(v) => set(n, { folder: v.replace(/\//g, '') })} placeholder="e.g. Invoices"
                         hint="Made when mail first goes there. For one inside another, make it in Mail first." />
                : <Select label="Folder" value={r.folder} options={folderOptions(r.folder)} onValue={(v) => {
                    if (v === NEW_FOLDER) { setTyping(new Set(typing).add(n)); set(n, { folder: '' }); }
                    else set(n, { folder: v });
                  }} />)}
              {r.action === 'forward' && (
                <Field label="Address" type="email" value={r.to} onValue={(v) => set(n, { to: v.trim() })} placeholder="accounts@example.com" required
                       hint="The email stays here too." />
              )}
              {r.action === 'label' && (
                <Select label="Label" value={r.label} onValue={(v) => set(n, { label: v })}
                        options={[['', 'Choose a label…'], ...labels.map((l): [string, string] => [l.id, l.name])]} />
              )}
            </div>
            <div class="actions">
              <Checkbox label="Stop here (don't apply later rules)" checked={r.stop} onChecked={(v) => set(n, { stop: v })} />
              <button type="button" class="link-button" onClick={() => { setRules(rules.filter((_, i) => i !== n)); setTyping(new Set()); }}>Remove</button>
            </div>
          </fieldset>
        ))}
        <div class="actions">
          <Button onClick={() => setRules([...rules, { field: 'from', contains: '', action: 'move', folder: '', label: '', to: '', stop: true }])}>Add a rule</Button>
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
        </div>
        {error && <Notice tone="error">{error}</Notice>}
        {done && <Notice tone="success">Saved. New mail follows these rules.</Notice>}
      </form>
    </Card>
  );
}

const KINDS: Array<[string, string]> = [
  ['iphone', 'iPhone or iPad'], ['android', 'Android phone'], ['mac', 'Mac'], ['windows', 'Windows PC (Outlook)'], ['other', 'Something else'],
];

function Phones({ server }: { server: ServerSettings }) {
  const [devices, reload] = useLoad(() => api<{ data: Device[] }>('/me/devices'), []);
  const [adding, setAdding] = useState(false);
  const [computer, setComputer] = useState(false);
  const [busy, error, run] = useAction();
  return (
    <>
      <div class={!HUB && !installed() ? 'owner-row owner-row--wide-first phones-row' : undefined}>
      <Card title="Phones and mail apps">
        <p class="muted">Each phone or mail app gets its own password. Remove a lost phone and only that one stops.</p>
        {devices.state === 'ready' && devices.data.data.length > 0 && (
          <table class="table">
            <thead><tr><th>Name</th><th>Added</th><th /></tr></thead>
            <tbody>
              {devices.data.data.map((d) => (
                <tr key={d.id}>
                  <td>{d.label}</td><td>{formatDate(d.created_at)}</td>
                  <td class="table__actions"><Button variant="danger" busy={busy} onClick={() => {
                    if (confirm(`Remove ${d.label}? Mail stops working on it straight away.`)) void run(async () => { await api(`/me/devices/${d.id}`, 'DELETE'); reload(); });
                  }}>Remove</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {error && <Notice tone="error">{error}</Notice>}
        <div class="actions"><Button variant="primary" onClick={() => setAdding(true)}>Add a phone</Button>{' '}<Button onClick={() => setComputer(true)}>Your files on a computer…</Button></div>
      </Card>
      {!HUB && <OnThisDevice />}
      </div>
      <Card title="Settings, if your app asks">
        <ServerTable server={server} />
      </Card>
      {computer && (
        <Modal title="Your files on a computer" onClose={() => setComputer(false)}>
          <div class="ui-modal__body">
            <p class="muted">Files opens in Finder or File Explorer like any other drive. Add a password for the computer first (Add a phone, then <em>Something else</em>), and sign in with your email address and that password.</p>
            <ul class="plain-list">
              <li><span><strong>Mac:</strong> in Finder, choose Go, then Connect to Server, and type <CopyText text={server.files} /></span></li>
              <li><span><strong>Windows:</strong> in File Explorer, right-click This PC, choose Map network drive, then <em>Connect to a Web site</em>, and type the same address.</span></li>
            </ul>
          </div>
          <div class="ui-modal__foot"><Button variant="primary" onClick={() => setComputer(false)}>Done</Button></div>
        </Modal>
      )}
      {adding && <AddPhone onClose={() => { setAdding(false); reload(); }} />}
    </>
  );
}

/** Inbox itself on the home screen, or installed on a computer. */
function OnThisDevice() {
  const install = useInstall();
  if (installed()) return null;
  const apple = /iPhone|iPad/.test(navigator.userAgent);
  return (
    <Card title="Or put Inbox itself on your phone">
      <p class="muted">It opens full screen from its own icon, like any other app. There's nothing to set up: just sign in.</p>
      {install
        ? <div class="actions"><Button variant="primary" onClick={install}>Install Inbox on this device</Button></div>
        : <ul class="plain-list">
            {!/Android/.test(navigator.userAgent) && <li><span><strong>iPhone or iPad:</strong> open Inbox in Safari, tap Share, then <em>Add to Home Screen</em>.</span></li>}
            {!apple && <li><span><strong>Android:</strong> open Inbox in Chrome, tap ⋮, then <em>Add to Home screen</em> or <em>Install app</em>.</span></li>}
          </ul>}
    </Card>
  );
}

function ServerTable({ server, password }: { server: ServerSettings; password?: string }) {
  const rows: Array<[string, string, string]> = [
    ['Email address and username', server.username, ''],
    ...(password ? [['Password', password, ''] as [string, string, string]] : []),
    ['Incoming server (IMAP)', server.incoming.host, `port ${server.incoming.port}, ${server.incoming.security}`],
    ['Outgoing server (SMTP)', server.outgoing.host, `port ${server.outgoing.port}, ${server.outgoing.security}`],
    ['Calendars (CalDAV)', server.calendars, ''],
    ['Files (WebDAV)', server.files, ''],
  ];
  return (
    <dl class="server-settings">
      {rows.map(([k, v, more]) => <div key={k}><dt>{k}</dt><dd><CopyText text={v} /> {more && <span class="muted">{more}</span>}</dd></div>)}
    </dl>
  );
}

function AddPhone({ onClose }: { onClose: () => void }) {
  const [label, setLabel] = useState('');
  const [kind, setKind] = useState('iphone');
  const [made, setMade] = useState<NewDevice | null>(null);
  const [busy, error, run] = useAction();
  return (
    <Modal title={made ? `Set up ${made.label}` : 'Add a phone'} onClose={onClose}>
      {!made ? (
        <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => setMade(await api<NewDevice>('/me/devices', 'POST', { label, kind }))); }}>
          <div class="ui-modal__body">
            <Select label="What is it?" value={kind} options={KINDS} onValue={setKind} />
            <Field label="A name for it" value={label} onValue={setLabel} placeholder="e.g. My iPhone" required />
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Next</Button></div>
        </form>
      ) : (
        <div class="ui-modal__body phone-setup">
          <ol class="howto__steps">
            {kind === 'iphone' || kind === 'mac' ? (
              <>
                <li><span class="howto__n">1</span><span>Point the {kind === 'mac' ? "iPhone's" : ''} camera at the code, and open the link it shows.{kind === 'mac' ? ' On the Mac itself, press Download profile instead.' : ''}</span></li>
                <li><span class="howto__n">2</span><span>Tap <strong>Add to iPhone</strong>, then <strong>Allow</strong>.</span></li>
                <li><span class="howto__n">3</span><span>Open <strong>Settings</strong>, tap <strong>Profile Downloaded</strong>, then <strong>Install</strong>.</span></li>
              </>
            ) : (
              <>
                <li><span class="howto__n">1</span><span>Point the phone's camera at the code and open the link. It shows these settings with copy buttons.</span></li>
                <li><span class="howto__n">2</span><span>In your mail app, choose <strong>Add account</strong>, then <strong>Other</strong> or <strong>IMAP</strong>.</span></li>
                <li><span class="howto__n">3</span><span>Copy in the address, password and servers.</span></li>
              </>
            )}
          </ol>
          <div class="phone-setup__qr" dangerouslySetInnerHTML={{ __html: made.qr_svg.replace(/^<\?xml[^>]*>/, '') }} />
          {(kind === 'mac' || kind === 'iphone') && <p><a class="btn" href={made.profile_url}>Download profile</a></p>}
          <ServerTable server={made.server} password={made.password} />
          <Notice tone="warning">This password is shown only now. The code and link stop working in 15 minutes.</Notice>
          <div class="actions"><Button variant="primary" onClick={onClose}>Done</Button></div>
        </div>
      )}
    </Modal>
  );
}

/** The calendar's settings, for this browser: they shape how the calendar looks here. */
function CalendarPrefs() {
  const p = useCalendarPrefs();
  const hours = Array.from({ length: 25 }, (_, h): [string, string] => [String(h), h === 24 ? 'Midnight' : showHour(h)]);
  return (
    <Card title="Calendar">
      <div class="form">
        <Select label="Weeks start on" value={p.weekStarts} onValue={(v) => p.setWeekStarts(v === 'su' ? 'su' : 'mo')}
                options={[['mo', 'Monday'], ['su', 'Sunday']]} />
        <div class="form-grid">
          <Select label="Working day starts" value={String(p.workStart)} onValue={(v) => p.setWorkStart(Math.min(Number(v), p.workEnd - 1))} options={hours.slice(0, 24)} />
          <Select label="and ends" value={String(p.workEnd)} onValue={(v) => p.setWorkEnd(Math.max(Number(v), p.workStart + 1))} options={hours.slice(1)} />
        </div>
        <Select label="New events remind me" value={p.reminder === null ? '' : String(p.reminder)}
                onValue={(v) => p.setReminder(v === '' ? null : Number(v))}
                options={[['', 'Not at all'], ...REMINDERS.map((m): [string, string] => [String(m), reminderText(m)])]}
                hint={HUB ? 'Reminders come by email, so they arrive even with Inbox closed.' : 'Reminders come by email, and as notifications on devices that have them on.'} />
        <p class="muted small">Saved straight away, for this browser. The day and week views show the working day without scrolling; the hours outside it are shaded.</p>
      </div>
    </Card>
  );
}
