/** The owner's area: Owner on its own install, set out as AstrologyStudio's is (People, Activity,
 * then Inbox's own: Mailboxes, Domains, DNS, Email, Email designs, Business, Files, Server,
 * Backups); Settings behind StudioHub, which keeps people, branding and backups itself. Each
 * part is a tab, so nothing has to be scrolled to. */

import { Ic } from '../icons';
import {
  Badge, Button, Card, Checkbox, ConfirmDangerous, CopyText, Field, Modal, Notice, PageHeader, Select, ServerPages, SettingsGate,
  StatusDot, Tabs, TextArea, formatDate,
} from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import {
  api, apiUrl, sizeText, upload, type AllSettings, type BrandAddress, type DnsRecord, type Domain, type DomainList, type Export, type Mailbox, type User, type RemovedAddress,
} from '../api';
import { HUB, OWNER, OWNER_LABEL, navigate, ownerPath } from '../router';
import { useSession } from '../session';
import { describe, useAction, useLoad } from '../ui';
import { EmailDesigns } from './EmailDesigns';
import { Screen } from './Shell';

type Section = [string, string, () => preact.ComponentChildren];

export function SettingsScreen({ path, address }: { path: string; address: string }) {
  const { session } = useSession();
  const [settings, reload] = useLoad(() => api<AllSettings>('/settings'), []);
  const owner = session.user.role === 'owner';
  return (
    <Screen path={path}>
      <SettingsGate allowed={owner}>
        <PageHeader title={OWNER_LABEL} intro={settings.state === 'ready' && settings.data.mail.domain ? `Email for @${settings.data.mail.domain}` : 'Set up email for your business'} />
        {settings.state === 'error' && <Notice tone="error">{settings.error}</Notice>}
        {settings.state === 'ready' && (
          <Tabs label={OWNER_LABEL} address={address} tabs={sections(settings.data, reload)} />
        )}
      </SettingsGate>
    </Screen>
  );
}

function sections(s: AllSettings, reload: () => void): Section[] {
  const at = (name: string) => `${OWNER}/${name}`;
  const domains: Section = [at('domain'), 'Domains', () => <Domains s={s} onSaved={reload} />];
  const mailboxes: Section = [at('mailboxes'), 'Mailboxes', () => <Mailboxes s={s} />];
  const dns: Section = [at('dns'), 'DNS', () => <Dns s={s} onSaved={reload} />];
  const email: Section = [at('email'), 'Email', () => <Sending s={s} onSaved={reload} />];
  const designs: Section = [at('designs'), 'Email designs', () => <EmailDesigns base={OWNER} onSaved={reload} />];
  const business: Section = [at('business'), 'Business', () => <BrandingTab s={s} onSaved={reload} />];
  const files: Section = [at('files'), 'Files', () => <FilesLimit />];
  const server: Section = [at('server'), 'Server', () => <Server s={s} />];
  const activity: Section = [at('activity'), 'Activity', () => <Activity />];
  if (HUB) return [domains, mailboxes, dns, email, designs, business, files, server, activity];
  return [
    [at('people'), 'People', () => <People s={s} />], activity,
    mailboxes, domains, dns, email, designs, business, files, server,
    [at('backups'), 'Backups', () => <Backups />],
  ];
}

function Attention({ s }: { s: AllSettings }) {
  if (!s.attention.length) return null;
  return (
    <>
      {s.attention.map((a) => (
        <Notice key={a.key} tone={a.level === 'high' ? 'warning' : 'info'}
                action={<Button onClick={() => navigate(ownerPath(a.link))}>Open</Button>}>{a.text}</Notice>
      ))}
    </>
  );
}

// ---------------------------------------------------------------------------- Domain

/** The business's domains, primary first. */
export function useDomains() {
  return useLoad(() => api<DomainList>('/domains'), []);
}

/** A domain list beside an address, when there's more than one domain. `value` is a domain id. */
function DomainSelect({ domains, value, onValue }: { domains: Domain[]; value: string; onValue: (id: string) => void }) {
  if (domains.length < 2) return null;
  return <Select label="Domain" value={value} onValue={onValue} options={domains.map((d) => [d.id, `@${d.name}`] as [string, string])} />;
}

function primaryId(domains: Domain[]): string {
  return domains.find((d) => d.default)?.id ?? '';
}

function Domains({ s, onSaved }: { s: AllSettings; onSaved: () => void }) {
  const { refresh } = useSession();
  const [domain, setDomain] = useState(s.mail.domain);
  const [business, setBusiness] = useState(s.business.name);
  const [busy, error, run] = useAction();
  const [done, setDone] = useState('');
  const [list, reloadList] = useDomains();
  const fixed = Boolean(s.mail.domain);
  const domainHint = s.mail.from_hub
    ? "Set in StudioHub's Business settings. Every Studio app uses it."
    : fixed
      ? "Mailboxes use it, so it can't change here. Add another domain below and make it the primary instead."
      : "What comes after the @ in everyone's address. You must own it.";
  return (
    <>
      <Attention s={s} />
      <Card title="Your business">
        <form class="form" onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api('/settings/business', 'PUT', { name: business });
            if (domain !== s.mail.domain) await api('/settings/domain', 'PUT', { domain });
            await refresh();
            setDone(fixed ? 'Saved.' : `Saved. Your mailbox is ready, and everyone you add gets one @${domain}.`);
            onSaved();
            reloadList();
          });
        }}>
          <Field label="Business name" value={business} onValue={setBusiness} hint="Shown on phones' set-up and in notices." />
          <Field label="Primary domain" value={domain} onValue={(v) => setDomain(v.trim().toLowerCase().replace(/^@/, ''))} placeholder="yourbakery.com.au"
                 disabled={fixed || s.mail.from_hub} required hint={domainHint} />
          {error && <Notice tone="error">{error}</Notice>}
          {done && <Notice tone="success">{done}</Notice>}
          <div class="actions"><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
        </form>
      </Card>
      {fixed && list.state === 'error' && <Notice tone="error">{list.error}</Notice>}
      {fixed && list.state === 'ready' && <DomainCards list={list.data} onChanged={() => { reloadList(); onSaved(); }} />}
    </>
  );
}

function DomainCards({ list, onChanged }: { list: DomainList; onChanged: () => void }) {
  const [name, setName] = useState('');
  const [busy, error, run] = useAction();
  const [note, setNote] = useState('');
  const [dnsFor, setDnsFor] = useState<Domain | null>(null);
  const [removing, setRemoving] = useState<Domain | null>(null);
  const [boxes] = useLoad(() => api<{ data: Mailbox[] }>('/mailboxes?limit=200'), []);
  const targets = boxes.state === 'ready' ? boxes.data.data.filter((m) => m.status === 'active') : [];
  const act = (work: () => Promise<unknown>, said: string) => run(async () => { await work(); setNote(said); onChanged(); });
  return (
    <>
      <Card title="Domains">
        <p class="muted">
          Mail for every domain comes in through the same mail server, <strong>{list.mail_host}</strong>. Anyone's address,
          or an extra address for them, can be on any of these domains. Your sending provider must have each domain set up too.
        </p>
        <table class="table">
          <thead><tr><th>Domain</th><th>Mail to unknown addresses</th><th /></tr></thead>
          <tbody>
            {list.data.map((d) => (
              <tr key={d.id}>
                <td>
                  <strong>{d.name}</strong> {d.default && <Badge tone="success">Primary</Badge>}
                  <br /><span class="muted">{d.used_by === 1 ? '1 address' : `${d.used_by} addresses`}{d.added_by ? ` · ${d.added_by.name}'s own` : ''}</span>
                </td>
                <td>
                  <Select label="Catch-all" value={d.catch_all?.mailbox_id ?? ''}
                          onValue={(v) => void act(() => api(`/domains/${d.id}/catch-all`, 'PUT', { mailbox_id: v || null }),
                                                   v ? `Mail to unknown addresses at ${d.name} now arrives in ${targets.find((t) => t.id === v)?.address ?? 'that mailbox'}.`
                                                     : `Mail to unknown addresses at ${d.name} is returned to the sender.`)}
                          options={[['', 'Returned to the sender'], ...targets.map((t) => [t.id, `Goes to ${t.address}`] as [string, string])]} />
                </td>
                <td class="table__actions">
                  <Button onClick={() => setDnsFor(d)}>DNS</Button>
                  {!d.default && !list.primary_from_hub && (
                    <Button busy={busy} onClick={() => void act(() => api(`/domains/${d.id}/primary`, 'POST'), `${d.name} is now the primary domain: new people get their address there.`)}>Make primary</Button>
                  )}
                  {!d.default && <Button variant="danger" onClick={() => setRemoving(d)}>Remove</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.primary_from_hub && <p class="muted">The primary domain is set in StudioHub's Business settings.</p>}
        <form class="inline-form" onSubmit={(e) => {
          e.preventDefault();
          void act(async () => { await api('/domains', 'POST', { name }); setName(''); }, `${name} added. Add its DNS records next (the DNS button).`);
        }}>
          <Field label="Add a domain" value={name} onValue={(v) => setName(v.trim().toLowerCase().replace(/^@/, ''))} placeholder="yourotherbusiness.com" />
          <Button type="submit" busy={busy}>Add</Button>
        </form>
        {error && <Notice tone="error">{error}</Notice>}
        {note && !error && <Notice tone="success">{note}</Notice>}
      </Card>
      {dnsFor && (
        <Modal title={`DNS for ${dnsFor.name}`} intro="Add these at whoever looks after the domain's DNS." onClose={() => setDnsFor(null)}>
          <div class="ui-modal__body"><DnsTable domainId={dnsFor.id} /></div>
        </Modal>
      )}
      {removing && (
        <ConfirmDangerous title={`Remove ${removing.name}?`} confirmText={removing.name} action="Remove it" busy={busy} error={error}
                          onCancel={() => setRemoving(null)}
                          onConfirm={() => void act(async () => { await api(`/domains/${removing.id}`, 'DELETE'); setRemoving(null); }, `${removing.name} removed.`)}>
          <p>Mail to {removing.name} stops arriving. Every address on it has to be changed or removed first.</p>
        </ConfirmDangerous>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------- Sending

function Sending({ s, onSaved }: { s: AllSettings; onSaved: () => void }) {
  const [relay, setRelay] = useState({ ...s.relay, password: '' });
  const [busy, error, run] = useAction();
  const [done, setDone] = useState(false);
  if (s.relay.from_hub) {
    return (
      <Card title="Sending">
        <p>Mail goes out through <strong>{s.relay.host}</strong>, set in StudioHub's Business settings.</p>
        <p class="muted">Change it there, and Inbox follows.</p>
      </Card>
    );
  }
  return (
    <div class="owner-row owner-row--wide-first">
    <Card title="Sending">
      <p class="muted">All mail leaves through your sending provider's SMTP server, so it arrives and isn't marked as spam. Inbox never sends straight to other servers.</p>
      <form class="form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { setDone(false); await api('/settings/sending', 'PUT', { ...relay, keep_password: true }); setDone(true); onSaved(); });
      }}>
        <div class="form-grid">
          <Field label="SMTP server" value={relay.host} onValue={(v) => setRelay({ ...relay, host: v })} placeholder="smtp.postmarkapp.com" required />
          <Field label="Port" type="number" value={String(relay.port)} onValue={(v) => setRelay({ ...relay, port: Number(v) || 587 })} />
          <Field label="Username" value={relay.username} onValue={(v) => setRelay({ ...relay, username: v })} autoComplete="off" />
          <Field label="Password" type="password" value={relay.password} onValue={(v) => setRelay({ ...relay, password: v })} autoComplete="new-password"
                 hint={s.relay.password_set ? 'Saved. Leave empty to keep it.' : ''} />
          <Select label="Security" value={relay.security} onValue={(v) => setRelay({ ...relay, security: v as typeof relay.security })}
                  options={[['starttls', 'STARTTLS (port 587, usual)'], ['tls', 'TLS from the start (port 465)'], ['none', 'None (testing only)']]} />
        </div>
        {error && <Notice tone="error">{error}</Notice>}
        {done && <Notice tone="success">Saved. Mail now goes out through {relay.host}.</Notice>}
        <div class="actions"><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
      </form>
    </Card>
    <EmailTest ready={s.relay.host !== ''} />
    </div>
  );
}

/** Send a test through the saved settings, to any address. */
function EmailTest({ ready }: { ready: boolean }) {
  const { session } = useSession();
  const [to, setTo] = useState(session.user.recovery_email || '');
  const [sent, setSent] = useState('');
  const [busy, error, run] = useAction();
  return (
    <form class="card form" onSubmit={(e) => {
      e.preventDefault();
      setSent('');
      void run(async () => { const r = await api<{ to: string }>('/settings/sending/test', 'POST', { to }); setSent(r.to); });
    }}>
      <h2 class="card__title">Send a test</h2>
      <p class="muted">Check the settings work: a short email goes to this address through your sending provider. An address outside Inbox shows it really leaves.</p>
      <Field label="Send it to" type="email" value={to} onValue={setTo} required placeholder="you@gmail.com" />
      {error && <Notice tone="error">{error}</Notice>}
      {sent && <Notice tone="success">Sent to {sent}. If it hasn't arrived in a few minutes, look in Junk, then check the settings.</Notice>}
      <div class="actions"><Button type="submit" busy={busy} disabled={!ready}>Send a test</Button></div>
    </form>
  );
}

// ---------------------------------------------------------------------------- Mailboxes

function usage(m: Mailbox): string {
  if (m.used_bytes === null) return `${m.quota_gb} GB`;
  return `${sizeText(m.used_bytes)} of ${m.quota_gb} GB`;
}

function statusOf(m: Mailbox) {
  if (m.status === 'disabled') return <Badge tone="warning">Switched off</Badge>;
  if (m.status === 'forwarding') return <Badge tone="danger">Leaving {m.delete_after ? formatDate(m.delete_after).split(',')[0] : ''}</Badge>;
  return <Badge tone="success">On</Badge>;
}

function Mailboxes({ s }: { s: AllSettings }) {
  const [again, setAgain] = useState(0);
  const [open, setOpen] = useState<Mailbox | null>(null);
  const [adding, setAdding] = useState(false);
  const [removed, setRemoved] = useState(false);
  const [exports, reloadExports] = useLoad(() => api<{ data: Export[] }>('/exports'), [again]);
  const changed = () => setAgain((n) => n + 1);
  if (!s.mail.domain) return <Notice>Choose your domain first (the Domains tab).</Notice>;
  return (
    <>
      <div class="toolbar">
        <Button variant="primary" onClick={() => setAdding(true)}>Shared mailbox</Button>
        <Button onClick={() => setRemoved(true)}>Removed addresses</Button>
        <span class="toolbar__link muted">Default size {s.mailboxes.default_quota_gb} GB · leavers forwarded {s.mailboxes.forward_days} days</span>
      </div>
      <ServerPages<Mailbox>
        of="mailboxes" again={again} row={49} head={42} problem={describe}
        load={(limit, offset) => api(`/mailboxes?limit=${limit}&offset=${offset}`)}
        empty={<p class="muted">No mailboxes yet.</p>}
      >
        {(rows) => (
          <table class="table table--click">
            <thead><tr><th>Address</th><th>Who</th><th>Used</th><th>Status</th></tr></thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.id} onClick={() => setOpen(m)} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && setOpen(m)}>
                  <td><strong>{m.address}</strong>{m.aliases.length > 0 && <span class="muted"> +{m.aliases.length}</span>}</td>
                  <td>{m.kind === 'shared' ? `Shared: ${m.members.map((x) => x.name).join(', ') || 'nobody yet'}` : m.person?.name ?? m.name}</td>
                  <td>{usage(m)}</td>
                  <td>{statusOf(m)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </ServerPages>
      {exports.state === 'ready' && exports.data.data.length > 0 && (
        <Card title="Copies to download">
          <ul class="plain-list">
            {exports.data.data.map((x) => (
              <li key={x.id}>
                {x.address}: {x.status === 'done' && x.download ? <a href={x.download}>Download ({sizeText(x.size)})</a>
                  : x.status === 'failed' ? <span class="danger">failed: {x.error}</span> : <span class="muted">being made… <button type="button" class="link-button" onClick={reloadExports}>Check</button></span>}
              </li>
            ))}
          </ul>
        </Card>
      )}
      {open && <MailboxBox mailbox={open} onClose={() => { setOpen(null); changed(); }} />}
      {removed && <RemovedBox onClose={() => { setRemoved(false); changed(); }} />}
      {adding && <SharedBox onClose={() => { setAdding(false); changed(); }} />}
    </>
  );
}

function whyKept(a: RemovedAddress): string {
  const until = a.until ? formatDate(a.until).split(',')[0] : '';
  if (a.kind === 'invited') return `Kept for someone you've invited, until ${until}`;
  if (a.kind === 'alias') return `Another address of ${a.mailbox}`;
  if (a.status === 'disabled') return 'Removed. Mailbox switched off, mail kept';
  return `Removed. Its mailbox will be deleted on ${until}`;
}

/** Addresses of people who've gone (and invitations not accepted), freed here to use again. */
function RemovedBox({ onClose }: { onClose: () => void }) {
  const [list, reload] = useLoad(() => api<{ data: RemovedAddress[] }>('/mailboxes/removed'), []);
  const [asking, setAsking] = useState<RemovedAddress | null>(null);
  const [note, setNote] = useState('');
  const [busy, error, run] = useAction();
  const rows = list.state === 'ready' ? list.data.data : [];
  const free = (a: RemovedAddress, confirm = '') => run(async () => {
    setNote('');
    await api('/mailboxes/removed/free', 'POST', { address: a.address, confirm });
    setAsking(null);
    setNote(`${a.address} can be used again.`);
    reload();
  });
  return (
    <Modal title="Removed addresses" intro="Addresses still kept after someone was removed. Free one to use it again now." onClose={onClose}>
      <div class="ui-modal__body">
        {list.state === 'loading' && <p class="muted">Loading…</p>}
        {list.state === 'error' && <Notice tone="error">{list.error}</Notice>}
        {list.state === 'ready' && !rows.length && <p class="muted">None. Every address that isn't in use is free.</p>}
        {rows.length > 0 && (
          <ul class="plain-list removed">
            {rows.map((a) => (
              <li key={a.address}>
                <div>
                  <strong>{a.address}</strong>{a.kind === 'mailbox' && a.name && <span class="muted"> {a.name}</span>}
                  <div class="muted">{whyKept(a)}{a.used_bytes ? ` · ${sizeText(a.used_bytes)} of mail` : ''}</div>
                </div>
                {a.kind === 'mailbox'
                  ? <Button variant="danger" onClick={() => setAsking(a)}>Delete and free</Button>
                  : <Button busy={busy} onClick={() => void free(a)}>Free</Button>}
              </li>
            ))}
          </ul>
        )}
        {error && !asking && <Notice tone="error">{error}</Notice>}
        {note && !error && <Notice tone="success">{note}</Notice>}
      </div>
      {asking && (
        <ConfirmDangerous title={`Delete ${asking.address}?`} confirmText={asking.address} action="Delete its mail and free it" busy={busy} error={error}
                          onCancel={() => setAsking(null)} onConfirm={() => void free(asking, asking.address)}>
          <p>The old mailbox, all its mail and any other addresses it has are deleted for good, and nothing more is forwarded. The address can then be
            given to someone else, who gets an empty mailbox and any new mail sent to it. If you might need the old mail, export a copy first: open the mailbox in the list.</p>
        </ConfirmDangerous>
      )}
    </Modal>
  );
}

function usePeople() {
  return useLoad(() => api<{ data: User[] }>('/users'), []);
}

function Members({ chosen, onChange }: { chosen: string[]; onChange: (ids: string[]) => void }) {
  const [people] = usePeople();
  if (people.state !== 'ready') return <p class="muted">Loading people…</p>;
  return (
    <fieldset class="consent">
      <legend>Who reads it (and can send as it)</legend>
      {people.data.data.filter((p) => p.mailbox).map((p) => (
        <Checkbox key={p.id} label={`${p.name} (${p.mailbox!.address})`} checked={chosen.includes(p.id)}
                  onChecked={(on) => onChange(on ? [...chosen, p.id] : chosen.filter((x) => x !== p.id))} />
      ))}
    </fieldset>
  );
}

function SharedBox({ onClose }: { onClose: () => void }) {
  const [list] = useDomains();
  const domains = list.state === 'ready' ? list.data.data : [];
  const [chosen, setChosen] = useState('');
  const domain = chosen || primaryId(domains);
  const [address, setAddress] = useState('');
  const [name, setName] = useState('');
  const [members, setMembers] = useState<string[]>([]);
  const [busy, error, run] = useAction();
  return (
    <Modal title="New shared mailbox" intro="An address several people read, like info@ or accounts@." onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api('/mailboxes', 'POST', { address, name, members, domain }); onClose(); }); }}>
        <div class="ui-modal__body">
          <Field label="Address (before the @)" value={address} onValue={(v) => setAddress(v.trim().toLowerCase())} placeholder="info" required />
          <DomainSelect domains={domains} value={domain} onValue={setChosen} />
          <Field label="Name" value={name} onValue={setName} placeholder="Acme Bakery" hint="The name people see on mail sent from it." />
          <Members chosen={members} onChange={setMembers} />
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Make it</Button></div>
      </form>
    </Modal>
  );
}

function MailboxBox({ mailbox, onClose }: { mailbox: Mailbox; onClose: () => void }) {
  const [m, setM] = useState(mailbox);
  const [local, setLocal] = useState(m.local_part);
  const [quota, setQuota] = useState(String(m.quota_gb));
  const [ownDomains, setOwnDomains] = useState(String(m.own_domains_max));
  const [ownAddresses, setOwnAddresses] = useState(String(m.own_addresses_max));
  const [alias, setAlias] = useState('');
  const [list] = useDomains();
  const domains = list.state === 'ready' ? list.data.data : [];
  const [domainId, setDomainId] = useState(m.domain_id ?? '');
  const [aliasDomain, setAliasDomain] = useState('');
  const [members, setMembers] = useState(m.members.map((x) => x.id));
  const [forwardTo, setForwardTo] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, error, run] = useAction();
  const [note, setNote] = useState('');
  const [all] = useLoad(() => api<{ data: Mailbox[] }>('/mailboxes?limit=200&kind=person'), []);
  const domain = domains.find((d) => d.id === domainId)?.name ?? m.domain;
  const moved = Boolean(domainId) && domainId !== m.domain_id;
  const act = (work: () => Promise<Mailbox | void>, said = 'Saved.') =>
    run(async () => {
      const got = await work();
      if (got) setM(got);
      setNote(said);
    });
  const targets = all.state === 'ready' ? all.data.data.filter((x) => x.id !== m.id && x.status === 'active') : [];
  return (
    <Modal title={m.address} intro={m.kind === 'shared' ? 'Shared mailbox' : m.person?.name ?? m.name} onClose={onClose}>
      <div class="ui-modal__body mailbox-box">
        <div class="form-grid">
          <Field label="Address" value={local} onValue={(v) => setLocal(v.trim().toLowerCase())} hint={`@${domain}. The old one keeps working.`} />
          <DomainSelect domains={domains} value={domainId} onValue={setDomainId} />
          <Field label="Size (GB)" type="number" value={quota} onValue={setQuota} hint={m.used_bytes !== null ? `${sizeText(m.used_bytes)} used` : ''} />
          {m.kind === 'person' && <>
            <Field label="Domains they can add" type="number" value={ownDomains} onValue={setOwnDomains} hint="Of their own, in My settings. 0: none." />
            <Field label="Addresses they can add" type="number" value={ownAddresses} onValue={setOwnAddresses} hint="More for this mailbox, themselves. 0: none." />
          </>}
        </div>
        <div class="actions">
          <Button variant="primary" busy={busy} onClick={() => void act(() => api<Mailbox>(`/mailboxes/${m.id}`, 'PATCH', {
            ...(local !== m.local_part || moved ? { address: local, ...(moved ? { domain: domainId } : {}) } : {}),
            ...(Number(quota) !== m.quota_gb ? { quota_gb: Number(quota) } : {}),
            ...(m.kind === 'shared' ? { members } : {}),
            ...(m.kind === 'person' && Number(ownDomains) !== m.own_domains_max ? { own_domains_max: Number(ownDomains) } : {}),
            ...(m.kind === 'person' && Number(ownAddresses) !== m.own_addresses_max ? { own_addresses_max: Number(ownAddresses) } : {}),
          }))}>Save</Button>
        </div>
        {m.kind === 'shared' && <Members chosen={members} onChange={setMembers} />}
        {m.forwards.length > 0 && (
          <p class="muted">Forwards {m.forwards.map((f) => `${f.all ? 'all mail' : 'some mail'} to ${f.to}`).join(', ')}.</p>
        )}
        <h3 class="side-title">Other addresses that arrive here</h3>
        <ul class="plain-list">
          {m.aliases.map((a) => (
            <li key={a}>{a} <button type="button" class="link-button" onClick={() => void act(() => api<Mailbox>(`/mailboxes/${m.id}/aliases/${encodeURIComponent(a)}`, 'DELETE'))}>Remove</button></li>
          ))}
          {!m.aliases.length && <li class="muted">None.</li>}
        </ul>
        <form class="inline-form" onSubmit={(e) => { e.preventDefault(); void act(() => api<Mailbox>(`/mailboxes/${m.id}/aliases`, 'POST', { address: alias, domain: aliasDomain || primaryId(domains) })).then(() => setAlias('')); }}>
          <Field label="Add an address" value={alias} onValue={(v) => setAlias(v.trim().toLowerCase())} placeholder="sales" />
          <DomainSelect domains={domains} value={aliasDomain || primaryId(domains)} onValue={setAliasDomain} />
          <Button type="submit" busy={busy}>Add</Button>
        </form>
        {m.kind === 'person' && (
          <>
            <h3 class="side-title">Switching off and leaving</h3>
            {m.status === 'active' && (
              <div class="actions">
                <Button busy={busy} onClick={() => void act(() => api<Mailbox>(`/mailboxes/${m.id}/disable`, 'POST'), 'Switched off. Mail is kept; phones stop.')}>Switch off</Button>
              </div>
            )}
            {m.status !== 'active' && (
              <div class="actions">
                <Button busy={busy} onClick={() => void act(() => api<Mailbox>(`/mailboxes/${m.id}/enable`, 'POST'), 'Switched back on.')}>Switch back on</Button>
              </div>
            )}
            {m.status === 'disabled' && (
              <form class="inline-form" onSubmit={(e) => { e.preventDefault(); void act(() => api<Mailbox>(`/mailboxes/${m.id}/forwarding`, 'POST', { forward_to: forwardTo || null }), 'New mail is forwarded; the mailbox will be deleted after that.'); }}>
                <Select label="They've left: forward new mail to" value={forwardTo} onValue={setForwardTo}
                        options={[['', 'Nobody'], ...targets.map((t) => [t.id, t.address] as [string, string])]} />
                <Button type="submit" busy={busy}>Forward, then delete</Button>
              </form>
            )}
            {m.status === 'forwarding' && (
              <Notice tone="warning" action={<Button busy={busy} onClick={() => void act(() => api<Mailbox>(`/mailboxes/${m.id}/extend`, 'POST', { days: 30 }), 'Kept 30 days longer.')}>Keep 30 days longer</Button>}>
                {m.forward_to ? `New mail goes to ${m.forward_to}. ` : ''}Deleted on {m.delete_after ? formatDate(m.delete_after) : '…'}, with all its mail.
              </Notice>
            )}
          </>
        )}
        <div class="actions">
          {m.kind === 'person' && <Button busy={busy} onClick={() => void act(async () => { await api(`/mailboxes/${m.id}/export`, 'POST'); }, 'A copy is being made. It appears under Copies to download.')}>Export a copy</Button>}
          {(m.kind === 'shared' || m.status !== 'active') && <Button variant="danger" onClick={() => setConfirmDelete(true)}>Delete now</Button>}
        </div>
        {error && <Notice tone="error">{error}</Notice>}
        {note && !error && <Notice tone="success">{note}</Notice>}
      </div>
      {confirmDelete && (
        <ConfirmDangerous title={`Delete ${m.address}?`} confirmText={m.address} action="Delete it and its mail" busy={busy} error={error}
                          onCancel={() => setConfirmDelete(false)}
                          onConfirm={() => void run(async () => { await api(`/mailboxes/${m.id}/delete`, 'POST', { confirm: m.address }); onClose(); })}>
          <p>The mailbox and all its mail are deleted for good. Mail sent to it afterwards is returned to the sender. Export a copy first if you might need it.</p>
        </ConfirmDangerous>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------------------- People

function People({ s }: { s: AllSettings }) {
  const { session } = useSession();
  const [people, reload] = usePeople();
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<User | null>(null);
  const [clearing, setClearing] = useState<User | null>(null);
  const [link, setLink] = useState<(Invite & { name: string }) | null>(null);
  const [, actError, act] = useAction();
  if (!s.mail.domain) return <Notice>Choose your domain first (the Domains tab), so people's addresses can be made.</Notice>;
  return (
    <>
      <div class="toolbar"><Button variant="primary" onClick={() => setAdding(true)}>Add a person</Button></div>
      {people.state === 'error' && <Notice tone="error">{people.error}</Notice>}
      {people.state === 'ready' && (
        <table class="table">
          <thead><tr><th>Name</th><th>Address</th><th>Signs in with</th><th>Role</th><th /></tr></thead>
          <tbody>
            {people.data.data.map((p) => (
              <tr key={p.id}>
                <td>{p.name}{p.invited && <> <Badge tone="warning">Invited</Badge></>}{p.two_step && <> <Badge tone="success">Two-step</Badge></>}</td>
                <td>{p.mailbox?.address ?? <span class="muted">no mailbox</span>}</td>
                <td>{p.email}{p.recovery_email && <><br /><span class="muted small">Recovery: {p.recovery_email}</span></>}</td>
                <td>{p.role === 'owner' ? 'Owner' : 'User'}</td>
                <td class="table__actions">
                  {p.invited && <Button onClick={() => void act(async () => setLink({ name: p.name, ...(await api<Invite>(`/users/${p.id}/invite`, 'POST')) }))}>Send again</Button>}
                  {p.two_step && p.id !== session.user.id && <Button onClick={() => setClearing(p)}>Turn off two-step</Button>}
                  {p.id !== session.user.id && <Button variant="danger" onClick={() => setRemoving(p)}>Remove</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {actError && <Notice tone="error">{actError}</Notice>}
      {adding && <AddPerson sending={s.relay.host !== '' || s.relay.from_hub} onClose={(sent) => { setAdding(false); if (sent) setLink(sent); reload(); }} />}
      {link && <InviteSent invite={link} onClose={() => { setLink(null); reload(); }} />}
      {clearing && (
        <Modal title={`Turn off two-step sign-in for ${clearing.name}?`} onClose={() => setClearing(null)}>
          <div class="ui-modal__body">
            <p>For when they've lost their phone and their recovery codes. Their password alone signs them in again, and they can set two-step sign-in up anew in My settings &gt; Sign-in.</p>
          </div>
          <div class="ui-modal__foot">
            <Button onClick={() => setClearing(null)}>Cancel</Button>
            <Button variant="danger" onClick={() => void act(async () => { await api(`/users/${clearing.id}/clear-two-step`, 'POST'); setClearing(null); reload(); })}>Turn it off</Button>
          </div>
        </Modal>
      )}
      {removing && <RemovePerson person={removing} people={people.state === 'ready' ? people.data.data : []} onClose={() => { setRemoving(null); reload(); }} />}
    </>
  );
}

interface Invite { invite_url: string; invite_sent: boolean }

function AddPerson({ sending, onClose }: { sending: boolean; onClose: (sent?: Invite & { name: string }) => void }) {
  const [list] = useDomains();
  const domains = list.state === 'ready' ? list.data.data : [];
  const [chosen, setChosen] = useState('');
  const domainId = chosen || primaryId(domains);
  const domain = domains.find((d) => d.id === domainId)?.name ?? '';
  const [name, setName] = useState('');
  const [address, setAddress] = useState('');
  const [touched, setTouched] = useState(false);
  const [clash, setClash] = useState('');
  const [how, setHow] = useState<'invite' | 'password'>('invite');
  const [invite, setInvite] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('user');
  const [ownDomains, setOwnDomains] = useState('0');
  const [ownAddresses, setOwnAddresses] = useState('0');
  const [busy, error, run] = useAction();
  useEffect(() => {
    if (!name.trim() || touched) return;
    const timer = setTimeout(() => {
      void api<{ local_part: string; clash: string }>(`/users/suggest-address?name=${encodeURIComponent(name)}&domain=${encodeURIComponent(domainId)}`)
        .then((s) => { setAddress(s.local_part); setClash(s.clash); }).catch(() => undefined);
    }, 250);
    return () => clearTimeout(timer);
  }, [name, touched, domainId]);
  const at = `${address || 'name'}@${domain}`;
  return (
    <Modal title="Add a person" intro="They get a mailbox straight away." onClose={() => onClose()}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          const made = await api<User & Partial<Invite>>('/users', 'POST', {
            name, address, domain: domainId, role, own_domains: Number(ownDomains) || 0, own_addresses: Number(ownAddresses) || 0,
            ...(how === 'invite' ? { invite } : { email: email || null, password }),
          });
          onClose(made.invite_url ? { name, invite_url: made.invite_url, invite_sent: Boolean(made.invite_sent) } : undefined);
        });
      }}>
        <div class="ui-modal__body">
          <Field label="Name" value={name} onValue={setName} required />
          <Field label="Address" value={address} onValue={(v) => { setTouched(true); setClash(''); setAddress(v.trim().toLowerCase()); }}
                 hint={clash ? `${clash}, so this is suggested instead. @${domain}` : `@${domain}`} required />
          <DomainSelect domains={domains} value={domainId} onValue={setChosen} />
          <fieldset class="choice">
            <legend>How they start</legend>
            <label class="check"><input type="radio" name="how" checked={how === 'invite'} onChange={() => setHow('invite')} /> Email them an invitation: they choose their own password</label>
            <label class="check"><input type="radio" name="how" checked={how === 'password'} onChange={() => setHow('password')} /> Choose a starting password and tell them</label>
          </fieldset>
          {how === 'invite' ? (
            <Field label="Their email address now" type="email" value={invite} onValue={setInvite} required
                   hint={`Outside Inbox: where the invitation goes, and later any password reset. They sign in with ${at}.${sending ? '' : ' Sending isn’t set up yet, so you’ll get the link to pass on.'}`} />
          ) : (
            <>
              <Field label="Signs in with (optional)" type="email" value={email} onValue={setEmail} hint={`Empty: their new address, ${at}.`} />
              <Field label="Starting password" type="password" value={password} onValue={setPassword} autoComplete="new-password" required hint="Tell them; they can change it in My settings > Sign-in." />
            </>
          )}
          <Select label="Role" value={role} onValue={setRole} options={[['user', 'User: reads and sends their mail'], ['owner', 'Owner: also manages Inbox']]} />
          <div class="form-grid">
            <Field label="Domains of their own" type="number" value={ownDomains} onValue={setOwnDomains} hint="How many they may add. 0: none." />
            <Field label="Addresses of their own" type="number" value={ownAddresses} onValue={setOwnAddresses} hint="Extra addresses they may add." />
          </div>
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>{how === 'invite' ? 'Add and invite' : 'Add'}</Button></div>
      </form>
    </Modal>
  );
}

function InviteSent({ invite, onClose }: { invite: Invite & { name: string }; onClose: () => void }) {
  return (
    <Modal title={invite.invite_sent ? `Invitation sent to ${invite.name}` : `Send ${invite.name} this link`} onClose={onClose}>
      <div class="ui-modal__body">
        {invite.invite_sent
          ? <p>They'll get an email with a link to choose their password. It works once, for 7 days. If it doesn't arrive, you can pass on this link yourself:</p>
          : <p>Sending isn't set up yet ({OWNER_LABEL} &gt; Email), so no email went. Pass this link on to them: it lets them choose their password, once, within 7 days.</p>}
        <CopyText text={invite.invite_url} />
      </div>
      <div class="ui-modal__foot"><Button variant="primary" onClick={onClose}>Done</Button></div>
    </Modal>
  );
}

function RemovePerson({ person, people, onClose }: { person: User; people: User[]; onClose: () => void }) {
  const { session } = useSession();
  const [forward, setForward] = useState(session.mailbox?.id ?? '');
  const [busy, error, run] = useAction();
  const others = people.filter((p) => p.id !== person.id && p.mailbox?.status === 'active');
  return (
    <Modal title={`Remove ${person.name}?`} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { await api(`/users/${person.id}/remove`, 'POST', { forward_to: forward || null }); onClose(); });
      }}>
        <div class="ui-modal__body">
          <p>They can't sign in any more, and their phones stop. Their new mail is forwarded for 90 days, then their mailbox is deleted. You can export a copy under Mailboxes before then, or free their address sooner with Removed addresses.</p>
          <Select label="Forward their new mail to" value={forward} onValue={setForward}
                  options={[...others.map((p) => [p.mailbox!.id, `${p.name} (${p.mailbox!.address})`] as [string, string]), ['', 'Nobody']]} />
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot"><Button variant="danger" type="submit" busy={busy}>Remove</Button></div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------- DNS & server

/** One domain's DNS records, checked now, and added through Cloudflare when there's a token. */
export function DnsTable({ domainId, cloudflare = false }: { domainId: string; cloudflare?: boolean }) {
  const [check, recheck] = useLoad(() => api<{ records: DnsRecord[]; ok: boolean }>(`/domains/${domainId}/dns-check`), [domainId]);
  const [busy, error, run] = useAction();
  const [note, setNote] = useState('');
  return (
    <>
      {check.state === 'error' && <Notice tone="error">{check.error}</Notice>}
      {check.state === 'ready' && (
        <table class="table dns">
          <thead><tr><th /><th>Type</th><th>Name</th><th>Value</th><th>For</th></tr></thead>
          <tbody>
            {check.data.records.map((r) => (
              <tr key={r.type + r.name}>
                <td><Ic name={r.ok ? 'check-circle' : r.advice_only ? 'info' : 'x-circle'} label={r.ok ? 'Right' : r.advice_only ? 'Advice' : 'Not right yet'} /></td>
                <td>{r.type}</td>
                <td><code>{r.name}</code></td>
                <td><code>{r.type === 'SRV' ? `0 1 ${r.port} ${r.value}` : r.type === 'MX' ? `${r.priority} ${r.value}` : r.value}</code></td>
                <td class="muted">{r.why}{!r.ok && r.found.length > 0 && <><br />Found: {r.found.join(', ')}</>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div class="actions">
        <Button onClick={recheck}>Check again</Button>
        {cloudflare && <Button variant="primary" busy={busy} onClick={() => void run(async () => {
          const done = await api<{ done: string[] }>(`/domains/${domainId}/dns-apply`, 'POST');
          setNote(done.done.length ? done.done.join('. ') + '.' : 'They were already right.');
          recheck();
        })}>Add them through Cloudflare</Button>}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {note && !error && <Notice tone="success">{note}</Notice>}
    </>
  );
}

function Dns({ s, onSaved }: { s: AllSettings; onSaved: () => void }) {
  const [list] = useDomains();
  const [chosen, setChosen] = useState('');
  const [token, setToken] = useState('');
  const [busy, error, run] = useAction();
  const [note, setNote] = useState('');
  const domains = list.state === 'ready' ? list.data.data : [];
  const domainId = chosen || primaryId(domains);
  return (
    <>
      <Card title="DNS records">
        {!s.mail.domain && <Notice>Choose your domain first.</Notice>}
        {list.state === 'error' && <Notice tone="error">{list.error}</Notice>}
        <DomainSelect domains={domains} value={domainId} onValue={setChosen} />
        {domainId && <DnsTable key={domainId} domainId={domainId} cloudflare={s.dns.cloudflare_token_set} />}
      </Card>
      <Card title="Cloudflare (optional)">
        <form class="inline-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api('/settings/dns', 'PUT', { cloudflare_token: token, keep_token: true }); setToken(''); setNote('Saved.'); onSaved(); }); }}>
          <Field label="API token" type="password" value={token} onValue={setToken} autoComplete="off"
                 hint={s.dns.cloudflare_token_set ? 'Saved. Paste a new one to replace it.' : 'A token with "Edit zone DNS" for your domains. Inbox then adds the records itself.'} />
          <Button type="submit" busy={busy}>Save</Button>
        </form>
      </Card>
      {error && <Notice tone="error">{error}</Notice>}
      {note && !error && <Notice tone="success">{note}</Notice>}
    </>
  );
}

function Server({ s }: { s: AllSettings }) {
  const [busy, error, run] = useAction();
  const [note, setNote] = useState('');
  const server = s.mail_server;
  return (
    <>
      <Card title="The mail server">
        <p>
          <StatusDot status={server.answering ? 'ok' : 'down'} label={server.answering ? 'Running' : 'Not answering'} />{' '}
          <span class="muted">{s.server.hostname}{server.queue ? `, ${server.queue} waiting to go out` : ''}</span>
        </p>
        {server.problem && <Notice tone="error">{server.problem}</Notice>}
        <p class="muted">Ports: {s.server.ports.smtp} (mail from other servers), {s.server.ports.imaps} (phones read), {s.server.ports.submission} and {s.server.ports.submissions} (phones send). Open them in your server provider's firewall.</p>
        <div class="actions">
          <Button busy={busy} onClick={() => void run(async () => { await api('/settings/certificate', 'POST'); setNote(`A certificate for ${s.server.hostname} has been asked for. It arrives in a minute or two once the DNS below is right.`); })}>Get certificate</Button>
        </div>
      </Card>
      {error && <Notice tone="error">{error}</Notice>}
      {note && !error && <Notice tone="success">{note}</Notice>}
    </>
  );
}

// ---------------------------------------------------------------------------- Files

interface FileLimitView { max_file_mb: number; can_change: boolean; why_not: string | null; min_mb: number; max_mb: number }

// ---------------------------------------------------------------------------- Branding

/** Too light for white words on it (the same rule as the emails: emaillook.py). */
function light(colour: string): boolean {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(colour.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b! > 0.4;
}

function LogoSlot({ title, hint, url, kind, busy, run, onSaved }: {
  title: string; hint: string; url: string; kind: 'light' | 'dark'; busy: boolean;
  run: (work: () => Promise<unknown>) => Promise<boolean>; onSaved: (said: string) => void;
}) {
  const query = kind === 'dark' ? '?kind=dark' : '';
  return (
    <div class="branding__slot">
      <b>{title}</b>
      <span class="muted small">{hint}</span>
      <div class={`branding__logo branding__logo--${kind}`}>{url ? <img src={url} alt="" /> : <span class="muted small">No logo</span>}</div>
      <div class="row">
        <label class="btn btn--plain">
          {url ? 'Change' : 'Upload'}
          <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden onChange={(e) => {
            const file = e.currentTarget.files?.[0];
            e.currentTarget.value = '';
            if (file) void run(async () => { await upload(`/settings/branding/logo${query}`, file); onSaved('Logo saved.'); });
          }} />
        </label>
        {url && <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api(`/settings/branding/logo${query}`, 'DELETE'); onSaved('Logo taken away.'); })}>Remove</Button>}
      </div>
    </div>
  );
}

/** The look of Inbox's own emails (invitations, password resets, notices): on its own install,
 * set here; behind StudioHub, its Business settings. */
function BrandingTab({ s, onSaved }: { s: AllSettings; onSaved: () => void }) {
  const b = s.branding;
  const [accent, setAccent] = useState(b.accent);
  const [footer, setFooter] = useState(b.email_footer);
  const [trading, setTrading] = useState(b.trading_name);
  const [address, setAddress] = useState<BrandAddress>(b.address);
  const [terms, setTerms] = useState(b.terms_url);
  const [privacy, setPrivacy] = useState(b.privacy_url);
  const [saved, setSaved] = useState('');
  const [website, setWebsite] = useState(false);
  const [busy, error, run] = useAction();
  const setLine = (k: keyof BrandAddress) => (v: string) => setAddress({ ...address, [k]: v });
  const shownName = trading || s.business.name || b.shown_name || 'Your business';
  const colour = /^#[0-9a-fA-F]{6}$/.test(accent) ? accent : b.default_accent;
  const place = [address.city, address.region, address.postcode].filter(Boolean).join(' ');
  const footerLines = [footer, shownName, address.line1, address.line2, place].join('\n').split('\n').map((l) => l.trim()).filter(Boolean);
  if (b.from_hub) {
    return (
      <Card title="Branding">
        <p>The logo, colour and footer in Inbox's emails come from StudioHub: change them in StudioHub's Business settings.</p>
      </Card>
    );
  }
  // As the emails go out: dark when they always do, each with that background's logo, or the other
  // one on a band of its own colour (email_design.py's _header).
  const dark = b.emails_dark;
  const own = dark ? b.logo_dark : b.logo;
  const other = dark ? b.logo : b.logo_dark;
  const logoSaved = (said: string) => { setSaved(said); onSaved(); };
  return (
    <div class="business">
      <div class="owner-row owner-row--wide-first">
        <Card title="Logo">
          <p class="muted small">At the top of Inbox's emails and sign-in page; without one, the business's name. PNG, JPEG, GIF or WebP, under 1 MB.</p>
          <div class="branding__logos">
            <LogoSlot title="For light backgrounds" hint="Emails and sign-in in light mode." url={b.logo} kind="light" busy={busy} run={run} onSaved={logoSaved} />
            <LogoSlot title="For dark backgrounds" hint="Emails and sign-in in dark mode." url={b.logo_dark} kind="dark" busy={busy} run={run} onSaved={logoSaved} />
          </div>
        </Card>
        <div class={`email-preview${dark ? ' email-preview--dark' : ''}`} role="group" aria-label="Preview of an email">
          <div class="email-preview__card" style={{ borderTopColor: colour }}>
            {own
              ? <img class="email-preview__logo" src={own} alt="" />
              : other
                ? <span class="email-preview__band"><img class="email-preview__logo" src={other} alt="" /></span>
                : <div class="email-preview__name">{shownName}</div>}
            <p>You've been given an email address at {shownName}. Choose a password to start using it:</p>
            <p><span class="email-preview__button" style={{ background: colour, color: light(colour) ? '#111827' : '#ffffff' }}>Choose my password</span></p>
            <div class="email-preview__footer">{footerLines.join(' · ')}</div>
          </div>
        </div>
      </div>
      <form class="card form" onSubmit={(e) => {
        e.preventDefault();
        setSaved('');
        void run(async () => { await api('/settings/branding', 'PUT', { accent, email_footer: footer, trading_name: trading, address, terms_url: terms, privacy_url: privacy }); setSaved('Saved.'); onSaved(); });
      }}>
        <div class="business__fields">
          <div class="form">
            <h2 class="card__title">Colour and footer</h2>
            <div class="form-grid">
              <div class="field">
                <span>Accent colour</span>
                <span class="row">
                  <input type="color" class="branding__colour" value={colour} onInput={(e) => setAccent(e.currentTarget.value)} aria-label="Pick the accent colour" />
                  <input class="input" value={accent} placeholder={b.default_accent} onInput={(e) => setAccent(e.currentTarget.value.trim())} aria-label="Accent colour as a hex code" />
                </span>
              </div>
              <Field label="Name shown (optional)" value={trading} onValue={setTrading} placeholder={s.business.name} />
            </div>
            <TextArea label="Footer" value={footer} onValue={setFooter} rows={2} hint="Above the business's name and address: a sign-off or phone number." />
          </div>
          <div class="form">
            <h2 class="card__title">Address</h2>
            <div class="form-grid">
              <Field label="Address" value={address.line1} onValue={setLine('line1')} autoComplete="address-line1" />
              <Field label="Second line" value={address.line2} onValue={setLine('line2')} autoComplete="address-line2" />
              <Field label="Town or city" value={address.city} onValue={setLine('city')} autoComplete="address-level2" />
              <Field label="State or region" value={address.region} onValue={setLine('region')} autoComplete="address-level1" />
              <Field label="Postcode" value={address.postcode} onValue={setLine('postcode')} autoComplete="postal-code" />
              <Field label="Country (AU, NZ…)" value={address.country} onValue={(v) => setLine('country')(v.toUpperCase().slice(0, 2))} />
            </div>
          </div>
        </div>
        <div class="business__links">
          <Field label="Terms address, linked on the sign-in page" type="url" value={terms} onValue={setTerms} placeholder={b.site_url ? `${b.site_url}/terms` : 'No link'} />
          <Field label="Privacy policy address" type="url" value={privacy} onValue={setPrivacy} placeholder={b.site_url ? `${b.site_url}/privacy` : 'No link'} />
        </div>
        <div class="actions">
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
          {b.site_url && <Button onClick={() => setWebsite(true)}>Your website…</Button>}
          <span class={`small ${error ? 'danger' : 'muted'}`} role="status">{error || saved}</span>
        </div>
      </form>
      {website && (
        <Modal title="Your website" onClose={() => setWebsite(false)}>
          <div class="ui-modal__body">
            <p>Inbox serves a simple page at <a href={b.site_url} target="_blank" rel="noopener">{b.site_url}</a>, with your logo
              and a link to sign in to webmail, until you put your own site there.</p>
            <p class="muted">Copy your site's files (index.html and the rest) into this folder on the server:</p>
            <CopyText text={b.website_folder} />
            <p class="muted small">Its address and its certificate are already set up. A terms.html and privacy.html there are what the sign-in page's Terms and Privacy policy links show, unless you set other addresses.</p>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** The biggest file anyone can upload: in Files, Save to Files, and from Finder or Explorer. */
function FilesLimit() {
  const [view, reload] = useLoad(() => api<FileLimitView>('/settings/files'), []);
  const [value, setValue] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, error, run, setError] = useAction();
  if (view.state === 'error') return <Notice tone="error">{view.error}</Notice>;
  if (view.state !== 'ready') return null;
  const v = view.data;
  const shown = value ?? String(v.max_file_mb);
  const save = () => run(async () => {
    const mb = Number(shown);
    if (!Number.isInteger(mb) || mb < v.min_mb || mb > v.max_mb) {
      setError(`Choose a whole number of MB, from ${v.min_mb} to ${v.max_mb.toLocaleString()}.`);
      return;
    }
    await api('/settings/files', 'PUT', { max_file_mb: mb });
    setValue(null);
    setSaved(true);
    reload();
  });
  return (
    <Card title="The biggest file">
      <p class="muted">The largest single file anyone can upload: in Files, with Save to Files, and from Finder or
        File Explorer. Each person's storage allowance still applies, so a file can't be bigger than that either.</p>
      {v.can_change ? (
        <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <Field label="Largest file (MB)" type="number" value={shown} onValue={(x) => { setValue(x); setSaved(false); }}
                 hint={`From ${v.min_mb} to ${v.max_mb.toLocaleString()} MB. 1,000 MB is 1 GB.`} />
          {error && <Notice tone="error">{error}</Notice>}
          {saved && <Notice tone="success">Saved: files up to {v.max_file_mb.toLocaleString()} MB can be uploaded now.</Notice>}
          <div class="actions"><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
        </form>
      ) : (
        <p>Files can be up to <strong>{v.max_file_mb.toLocaleString()} MB</strong>. {v.why_not}</p>
      )}
      <p class="small muted">Attachments on emails are separate: most mail providers take up to about 25 MB, so that
        stays the limit for sending.</p>
    </Card>
  );
}

// ---------------------------------------------------------------------------- Backups

/** Backups are encrypted; the recovery key opens them on another server (design §8.1). Behind
 * StudioHub, backups are the hub's, with its own recovery key. */
function Backups() {
  const [view, reload] = useLoad(() => api<{ recovery: { waiting: boolean; public: string } }>('/settings/backups'), []);
  const [downloaded, setDownloaded] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();
  if (view.state !== 'ready') return view.state === 'error' ? <Notice tone="error">{view.error}</Notice> : null;
  const r = view.data.recovery;
  const post = (path: string) => run(async () => { await api(path, 'POST'); setAsking(false); setDownloaded(false); reload(); });
  return (
    <Card title="Recovery key">
      <p class="muted">Inbox backs everything up every day, encrypted, so a backup copied anywhere shows nothing.
        This server opens its own; the recovery key opens them on another server, if this one is ever lost.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {r.waiting ? (
        <>
          <Notice tone="warning">Download the recovery key and keep it somewhere safe, away from this server (a password
            manager is ideal). Without it, backups can't be opened anywhere else.</Notice>
          <div class="actions">
            <a class="btn btn--primary" href={apiUrl('/settings/recovery-key')} download onClick={() => setDownloaded(true)}>Download the recovery key</a>
            <Button disabled={!downloaded} busy={busy} onClick={() => void post('/settings/recovery-key/kept')}>I've kept it safe</Button>
          </div>
          <p class="small muted">Once you say it's kept, Inbox forgets it.</p>
        </>
      ) : (
        <>
          <p>Kept. Its public half: <code class="small">{r.public}</code></p>
          {asking ? (
            <Notice tone="warning" action={<>
              <Button variant="primary" busy={busy} onClick={() => void post('/settings/recovery-key/new')}>Make a new one</Button>
              <Button onClick={() => setAsking(false)}>Keep this one</Button>
            </>}>Backups from now on will need the new key. Older ones still need the old key, so keep that too.</Notice>
          ) : <Button onClick={() => setAsking(true)}>Lost it? Make a new one…</Button>}
        </>
      )}
      <p class="small muted">On another server: <code>inbox restore FILE --key recovery-key.txt</code></p>
    </Card>
  );
}

// ---------------------------------------------------------------------------- Activity

function Activity() {
  return (
    <ServerPages<{ kind: string; text: string; created_at: string }>
      of="activity" row={41} head={42} problem={describe}
      load={(limit, offset) => api(`/settings/activity?limit=${limit}&offset=${offset}`)}
      empty={<p class="muted">Nothing yet.</p>}
    >
      {(rows) => (
        <table class="table">
          <thead><tr><th>When</th><th>What</th></tr></thead>
          <tbody>{rows.map((r, n) => <tr key={n}><td>{formatDate(r.created_at)}</td><td>{r.text}</td></tr>)}</tbody>
        </table>
      )}
    </ServerPages>
  );
}
