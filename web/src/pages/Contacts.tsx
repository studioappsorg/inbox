/**
 * Contacts (design: docs/Contacts-Design.md): each mailbox's address book, kept by the mail server,
 * so the same contacts show on phones and computers set up with the account. They open in a narrow
 * window where a new message opens, over whatever you're doing: whose (yours, or a team's you're
 * in), the contacts by name with a search, and the open one, to change, write to, or delete.
 *
 * Contacts are also added from a message (Add to contacts, beside an address that isn't one yet),
 * and suggested as you type who a message is to.
 *
 * The rail's Contacts, and the address /contacts or /contacts/<mailbox>, open the window.
 */

import { Ic } from '../icons';
import { Button, EmptyState, Field, Modal, Notice } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type Contact, type MyBox } from '../api';
import { useAction, useLoad } from '../ui';
import { MailWindow } from '../windows';
import { emailTo } from './Mail';

/** The window: open or not, and whose contacts (a mailbox id; '' for your own). */
const shown = { open: false, box: '' };
const listeners = new Set<() => void>();
const tell = () => listeners.forEach((l) => l());

export function openContacts(box = ''): void {
  shown.open = true;
  shown.box = box || shown.box;
  tell();
}
export function closeContacts(): void {
  shown.open = false;
  tell();
}
export function useContactsOpen(): boolean {
  const [open, setOpen] = useState(shown.open);
  useEffect(() => {
    const l = () => setOpen(shown.open);
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, []);
  return open;
}

const WIDTH = 400; // one column: a name and an address, or a contact's fields

/** The Contacts window, put on every screen (Shell's Screen); shows when it's open. */
export function ContactsWindow() {
  const open = useContactsOpen();
  const [boxId, setBoxId] = useState(shown.box);
  useEffect(() => {
    const l = () => setBoxId(shown.box);
    listeners.add(l);
    return () => { listeners.delete(l); };
  }, []);
  const [boxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  if (!open) return null;
  const mine = boxes.state === 'ready' ? boxes.data.data : [];
  const box = mine.find((b) => b.id === boxId) ?? mine[0] ?? null;
  const name = (b: MyBox) => (b.shared ? b.name || b.address : 'My contacts');
  return (
    <MailWindow title="Contacts" width={WIDTH} place={{ slot: 0, layer: 0, z: 0 }} onFront={() => undefined} onClose={closeContacts}>
      <div class="contacts-window">
        {boxes.state === 'error' && <Notice tone="error">{boxes.error}</Notice>}
        {mine.length > 1 && box && (
          <label class="contacts-window__whose">
            <span class="sr-only">Whose contacts</span>
            <select value={box.id} onChange={(e) => { shown.box = e.currentTarget.value; tell(); }}>
              {mine.map((b) => <option key={b.id} value={b.id}>{name(b)}</option>)}
            </select>
          </label>
        )}
        {box && <ContactsPane key={box.id} box={box} />}
      </div>
    </MailWindow>
  );
}

/** What's open: a contact being looked at or changed, or a new one. */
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
  return (
    <div class={`contacts${open ? ' has-open' : ''}`}>
      <section class="contacts__list" aria-label="Contacts">
        <form class="contacts__search" role="search" onSubmit={(e) => e.preventDefault()}>
          <input type="search" placeholder="Search contacts" value={typed} aria-label="Search contacts"
                 onInput={(e) => setTyped(e.currentTarget.value)} />
          <Button variant="primary" onClick={() => setOpen({ contact: null })}><Ic name="plus" /> New</Button>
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
      {open && (
        <section class="contacts__open" aria-label="The contact">
          <ContactCard key={open.contact?.id ?? 'new'} box={box} contact={open.contact} onBack={() => setOpen(null)} onChanged={changed} />
        </section>
      )}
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
        <button type="button" class="btn contacts__back" onClick={onBack} aria-label="Back to the contacts"><Ic name="chevron-left" /> Contacts</button>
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
