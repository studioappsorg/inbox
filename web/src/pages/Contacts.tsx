/**
 * Contacts (design: docs/Contacts-Design.md): each mailbox's address book, kept by the mail server,
 * so the same contacts show on phones and computers set up with the account. On the left, whose:
 * yours, and each team's you're in. In the middle, the contacts by name, with a search. On the
 * right, the open one: its name and address, to change, write to, or delete.
 *
 * Contacts are also added from a message (Add to contacts, beside an address that isn't one yet),
 * and suggested as you type who a message is to.
 *
 * The address says whose: /contacts (yours), /contacts/<mailbox>.
 */

import { Ic } from '../icons';
import { Button, EmptyState, Field, Modal, Notice, type PanelContent } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type Contact, type MyBox } from '../api';
import { navigate } from '../router';
import { useAction, useLoad } from '../ui';
import { emailTo } from './Mail';
import { Screen, rememberPlace } from './Shell';

const contactsHref = (box: string) => `/contacts/${encodeURIComponent(box)}`;

export function ContactsScreen({ path }: { path: string }) {
  const [boxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const mine = boxes.state === 'ready' ? boxes.data.data : [];
  const wanted = decodeURIComponent(path.split('/')[2] ?? '');
  const box = mine.find((b) => b.id === wanted) ?? mine[0] ?? null;
  useEffect(() => rememberPlace('contacts', path), [path]);
  const left: PanelContent = {
    title: 'Contacts',
    body: (
      <ul class="folders contacts-books">
        {mine.map((b) => (
          <li key={b.id}>
            <a href="#" class={`folder${box?.id === b.id ? ' is-active' : ''}`} title={b.address}
               onClick={(e) => { e.preventDefault(); navigate(contactsHref(b.id)); }}>
              <span class="folder__name"><Ic name={b.shared ? 'users' : 'user'} /> {b.shared ? b.name || b.address : 'My contacts'}</span>
            </a>
          </li>
        ))}
      </ul>
    ),
  };
  return (
    <Screen path={path} left={left}>
      {boxes.state === 'error' && <Notice tone="error">{boxes.error}</Notice>}
      {boxes.state === 'loading' && <p class="muted">Loading…</p>}
      {box && <ContactsPane key={box.id} box={box} />}
    </Screen>
  );
}

/** What's on the right: a contact being looked at or changed, or a new one. */
type Open = { contact: Contact } | { contact: null };

function ContactsPane({ box }: { box: MyBox }) {
  const [typed, setTyped] = useState('');
  const [again, setAgain] = useState(0);
  const [list] = useLoad(() => api<{ data: Contact[] }>(`/contacts/${box.id}`), [box.id, again]);
  const [open, setOpen] = useState<Open | null>(null);
  const all = list.state === 'ready' ? list.data.data : [];
  const words = typed.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const shown = words.length ? all.filter((c) => words.every((w) => `${c.name} ${c.emails.join(' ')}`.toLowerCase().includes(w))) : all;
  const changed = (now: Contact | null) => {
    forgetContacts(box.id);
    setAgain((n) => n + 1);
    setOpen(now ? { contact: now } : null);
  };
  const title = box.shared ? `${box.name || box.address}: contacts` : 'My contacts';
  return (
    <div class={`notes contacts${open ? ' has-open' : ''}`}>
      <section class="notes__list" aria-label="Contacts">
        <header class="notes__head">
          <h1>{title}</h1>
          <Button variant="primary" onClick={() => setOpen({ contact: null })}><Ic name="plus" /> New contact</Button>
        </header>
        <form class="notes__search" role="search" onSubmit={(e) => e.preventDefault()}>
          <input type="search" placeholder="Search contacts" value={typed} aria-label="Search contacts"
                 onInput={(e) => setTyped(e.currentTarget.value)} />
        </form>
        {list.state === 'error' && <Notice tone="error">{list.error}</Notice>}
        {list.state === 'ready' && !shown.length && (
          <EmptyState title={words.length ? 'No contacts found' : 'No contacts yet'}>
            {words.length ? <p>Try other words.</p> : <p>Press New contact, or Add to contacts beside an address in a message.</p>}
          </EmptyState>
        )}
        <ul class="notes__items" role="list">
          {shown.map((c) => (
            <li key={c.id}>
              <button type="button" class={`note-row${open?.contact?.id === c.id ? ' is-open' : ''}`} onClick={() => setOpen({ contact: c })}>
                <span class="note-row__title">{c.name || c.email}</span>
                <span class="note-row__meta muted">{c.name ? c.email : c.phones[0] ?? ''}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section class="notes__open" aria-label="The contact">
        {open ? (
          <ContactCard key={open.contact?.id ?? 'new'} box={box} contact={open.contact} onBack={() => setOpen(null)} onChanged={changed} />
        ) : (
          <div class="notes__none"><p class="muted">{all.length ? 'Choose a contact.' : ''}</p></div>
        )}
      </section>
    </div>
  );
}

function ContactCard({ box, contact, onBack, onChanged }: {
  box: MyBox; contact: Contact | null; onBack: () => void; onChanged: (now: Contact | null) => void;
}) {
  const [name, setName] = useState(contact?.name ?? '');
  const [email, setEmail] = useState(contact?.email ?? '');
  const [deleting, setDeleting] = useState(false);
  const [saved, setSaved] = useState(false);
  const [busy, error, run] = useAction();
  useEffect(() => setSaved(false), [name, email]);
  const unchanged = contact !== null && name.trim() === contact.name && email.trim().toLowerCase() === contact.email.toLowerCase();
  const save = () => run(async () => {
    const now = contact
      ? await api<Contact>(`/contacts/${box.id}/${contact.id}`, 'PATCH', { name: name.trim(), email: email.trim() })
      : await api<Contact>(`/contacts/${box.id}`, 'POST', { name: name.trim(), email: email.trim() });
    onChanged(now);
    setSaved(true);
  });
  return (
    <div class="contact-card">
      <div class="notes__tools">
        <button type="button" class="btn notes__back" onClick={onBack} aria-label="Back to the contacts"><Ic name="chevron-left" /> Contacts</button>
        {contact && <Button onClick={() => emailTo(box.id, contact.name ? `${contact.name} <${contact.email}>` : contact.email)}><Ic name="mail" /> Write</Button>}
        {contact && <Button variant="danger" onClick={() => setDeleting(true)}>Delete</Button>}
      </div>
      <form class="form contact-card__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <h2>{contact ? contact.name || contact.email : 'New contact'}</h2>
        <Field label="Name" value={name} onValue={setName} placeholder="Ada Lovelace" />
        <Field label="Email" type="email" value={email} onValue={setEmail} placeholder="ada@example.com" required />
        {contact && contact.emails.length > 1 && (
          <p class="muted small">Also: {contact.emails.slice(1).join(', ')} (change these on your phone).</p>
        )}
        {contact && contact.phones.length > 0 && <p class="muted small">Phone: {contact.phones.join(', ')}</p>}
        {error && <Notice tone="error">{error}</Notice>}
        {saved && !error && <Notice tone="success">Saved.</Notice>}
        <div class="actions"><Button variant="primary" type="submit" busy={busy} disabled={unchanged}>{contact ? 'Save' : 'Add contact'}</Button></div>
      </form>
      {deleting && contact && (
        <Modal title={`Delete ${contact.name || contact.email}?`} onClose={() => setDeleting(false)}>
          <div class="ui-modal__body">
            <p>They're taken out of {box.shared ? `${box.name || box.address}'s` : 'your'} contacts, here and on phones set up with the account.</p>
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div class="ui-modal__foot">
            <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api(`/contacts/${box.id}/${contact.id}`, 'DELETE'); setDeleting(false); onChanged(null); })}>Delete</Button>
            <Button onClick={() => setDeleting(false)}>Cancel</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** Contacts as you type who a message is to: the last address being typed, matched by name or
 * address in the mailbox's contacts (loaded once per mailbox). */
const cache = new Map<string, Promise<Contact[]>>();
export function contactsOf(box: string): Promise<Contact[]> {
  let found = cache.get(box);
  if (!found) {
    found = api<{ data: Contact[] }>(`/contacts/${box}`).then((r) => r.data).catch(() => []);
    cache.set(box, found);
    setTimeout(() => cache.delete(box), 60_000);
  }
  return found;
}
export function forgetContacts(box: string): void { cache.delete(box); }
