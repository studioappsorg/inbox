/** Settings (owners): the domain, sending, mailboxes, people, DNS and the mail server, and what's
 * happened. Each part is a tab, so nothing has to be scrolled to. */

import { Ic } from '../icons';
import { PasswordsSettingsPage } from './Passwords';
import {
  Badge, Button, Card, Checkbox, ConfirmDangerous, Field, Modal, Notice, PageHeader, Select, ServerPages, SettingsGate,
  StatusDot, Tabs, formatDate,
} from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import {
  api, apiUrl, sizeText, type AllSettings, type DnsRecord, type Domain, type DomainList, type Export, type Mailbox, type User,
} from '../api';
import { HUB, navigate } from '../router';
import { useSession } from '../session';
import { describe, useAction, useLoad } from '../ui';
import { Screen } from './Shell';

export function SettingsScreen({ path, address }: { path: string; address: string }) {
  const { session } = useSession();
  const [settings, reload] = useLoad(() => api<AllSettings>('/settings'), []);
  const owner = session.user.role === 'owner';
  return (
    <Screen path={path}>
      <SettingsGate allowed={owner}>
        <PageHeader title="Settings" intro={settings.state === 'ready' && settings.data.mail.domain ? `Email for @${settings.data.mail.domain}` : 'Set up email for your business'} />
        {settings.state === 'error' && <Notice tone="error">{settings.error}</Notice>}
        {settings.state === 'ready' && (
          <Tabs label="Settings" address={address} tabs={[
            ['/settings/domain', 'Domains', () => <Domains s={settings.data} onSaved={reload} />],
            ['/settings/sending', 'Sending', () => <Sending s={settings.data} onSaved={reload} />],
            ['/settings/mailboxes', 'Mailboxes', () => <Mailboxes s={settings.data} />],
            ...(HUB ? [] : [['/settings/people', 'People', () => <People s={settings.data} />] as [string, string, () => preact.ComponentChildren]]),
            ['/settings/dns', 'DNS', () => <Dns s={settings.data} onSaved={reload} />],
            ['/settings/files', 'Files', () => <FilesLimit />],
            ['/settings/passwords', 'Passwords', () => <PasswordsSettingsPage />],
            ['/settings/server', 'Server', () => <Server s={settings.data} />],
            ...(HUB ? [] : [['/settings/backups', 'Backups', () => <Backups />] as [string, string, () => preact.ComponentChildren]]),
            ['/settings/activity', 'Activity', () => <Activity />],
          ]} />
        )}
      </SettingsGate>
    </Screen>
  );
}

function Attention({ s }: { s: AllSettings }) {
  if (!s.attention.length) return null;
  return (
    <>
      {s.attention.map((a) => (
        <Notice key={a.key} tone={a.level === 'high' ? 'warning' : 'info'}
                action={<Button onClick={() => navigate(a.link)}>Open</Button>}>{a.text}</Notice>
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
  const [exports, reloadExports] = useLoad(() => api<{ data: Export[] }>('/exports'), [again]);
  const changed = () => setAgain((n) => n + 1);
  if (!s.mail.domain) return <Notice>Choose your domain first (the Domains tab).</Notice>;
  return (
    <>
      <div class="toolbar">
        <Button variant="primary" onClick={() => setAdding(true)}>Shared mailbox</Button>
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
      {adding && <SharedBox onClose={() => { setAdding(false); changed(); }} />}
    </>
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
                <td>{p.name}</td>
                <td>{p.mailbox?.address ?? <span class="muted">no mailbox</span>}</td>
                <td>{p.email}</td>
                <td>{p.role === 'owner' ? 'Owner' : 'User'}</td>
                <td class="table__actions">{p.id !== session.user.id && <Button variant="danger" onClick={() => setRemoving(p)}>Remove</Button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {adding && <AddPerson onClose={() => { setAdding(false); reload(); }} />}
      {removing && <RemovePerson person={removing} people={people.state === 'ready' ? people.data.data : []} onClose={() => { setRemoving(null); reload(); }} />}
    </>
  );
}

function AddPerson({ onClose }: { onClose: () => void }) {
  const [list] = useDomains();
  const domains = list.state === 'ready' ? list.data.data : [];
  const [chosen, setChosen] = useState('');
  const domainId = chosen || primaryId(domains);
  const domain = domains.find((d) => d.id === domainId)?.name ?? '';
  const [name, setName] = useState('');
  const [address, setAddress] = useState('');
  const [touched, setTouched] = useState(false);
  const [clash, setClash] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('user');
  const [busy, error, run] = useAction();
  useEffect(() => {
    if (!name.trim() || touched) return;
    const timer = setTimeout(() => {
      void api<{ local_part: string; clash: string }>(`/users/suggest-address?name=${encodeURIComponent(name)}&domain=${encodeURIComponent(domainId)}`)
        .then((s) => { setAddress(s.local_part); setClash(s.clash); }).catch(() => undefined);
    }, 250);
    return () => clearTimeout(timer);
  }, [name, touched, domainId]);
  return (
    <Modal title="Add a person" intro="They get a mailbox straight away." onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { await api('/users', 'POST', { name, address, domain: domainId, email: email || null, password, role }); onClose(); });
      }}>
        <div class="ui-modal__body">
          <Field label="Name" value={name} onValue={setName} required />
          <Field label="Address" value={address} onValue={(v) => { setTouched(true); setClash(''); setAddress(v.trim().toLowerCase()); }}
                 hint={clash ? `${clash}, so this is suggested instead. @${domain}` : `@${domain}`} required />
          <DomainSelect domains={domains} value={domainId} onValue={setChosen} />
          <Field label="Signs in with (optional)" type="email" value={email} onValue={setEmail} hint={`Empty: their new address, ${address || 'name'}@${domain}.`} />
          <Field label="Starting password" type="password" value={password} onValue={setPassword} autoComplete="new-password" required hint="Tell them; they can change it." />
          <Select label="Role" value={role} onValue={setRole} options={[['user', 'User: reads and sends their mail'], ['owner', 'Owner: also manages Inbox']]} />
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Add</Button></div>
      </form>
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
          <p>They can't sign in any more, and their phones stop. Their new mail is forwarded for 90 days, then their mailbox is deleted. You can export a copy under Mailboxes before then.</p>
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
