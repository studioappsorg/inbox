/** The signed-in layout: the app bar across the top, then the current screen, with what to do
 * next (or the folders, calendars or files of the tool you're in) on the left, and Mail, Contacts,
 * Calendar, Files and Notes on the toolbar down the right, and Passwords (its own app) when the
 * person has it. */

import { UnlockHost } from '../crypto/unlock';
import { PanelButtons, ToolRail, Toolbar, Workspace, settingsItem, useTheme, type PanelContent, type ToolbarItem } from '@studioapps/ui';
import type { ComponentChildren } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { HUB, Link, match, navigate, usePath } from '../router';
import { useSession } from '../session';
import { CalendarIcon, ContactsIcon, FilesIcon, Ic, MailIcon, NotesIcon, PasswordsIcon } from '../icons';
import { CalendarScreen } from './Calendar';
import { ContactsWindow, openContacts, useContactsOpen } from './Contacts';
import { FilesScreen } from './Files';
import { NotesScreen, quickNote } from './Notes';
import { MailScreen } from './Mail';
import { MySettings } from './MySettings';
import { SettingsScreen } from './Settings';

/** The screen before Contacts was asked for, to stay on while its window opens. */
let before = '/mail';

export function Shell() {
  const raw = usePath();
  const { session } = useSession();
  useEffect(() => {
    // Passwords is its own app in StudioHub: the toolbar's button goes there.
    if (raw === '/passwords') { location.assign('/passwords/'); return; }
    if (raw === '/') navigate(session.mailbox ? '/mail' : session.user.role === 'owner' ? '/settings/domain' : '/mail', { replace: true });
    // Contacts is a window over the screen you were on, not a screen of its own.
    else if (raw === '/contacts' || raw.startsWith('/contacts/')) {
      openContacts(decodeURIComponent(raw.split('/')[2] ?? ''));
      navigate(before, { replace: true });
    } else before = raw + location.search;
  }, [raw]);
  // Meanwhile the screen you were on stays as it is (a message being written stays open).
  const contacts = raw === '/contacts' || raw.startsWith('/contacts/');
  const path = raw === '/' ? '/mail' : contacts ? before.split('?')[0]! : raw;
  const query = location.search;

  if (path === '/mail' || match('/mail/:box', path)) {
    return <MailScreen box={match('/mail/:box', path)?.box ?? null} />;
  }
  if (path === '/calendar') return <CalendarScreen />;
  if (path === '/files' || path.startsWith('/files/')) return <FilesScreen path={path} />;
  if (path === '/notes' || path.startsWith('/notes/')) return <NotesScreen path={path} />;
  if (path.startsWith('/settings')) {
    return <SettingsScreen path={path} address={path + query} />;
  }
  if (path.startsWith('/me')) {
    return <Screen path={path}><MySettings address={path + query} /></Screen>;
  }
  return <Screen path={path}><div class="empty"><h2>Not found</h2><p><Link href="/mail">Go to your mail</Link></p></div></Screen>;
}

/** The app's name, with its envelope to the left at the size of the letters. */
function InboxBrand() {
  return (
    <Link href="/mail" class="brand brand--link inbox-brand" aria-label="Inbox: home">
      <svg class="inbox-brand__mark" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="2.5" y="5" width="19" height="14" rx="2.5" />
        <path d="m3.5 7 8.5 6.5L20.5 7" />
      </svg>
      Inbox
    </Link>
  );
}

export function AppBar() {
  const path = usePath();
  const { session, signOut } = useSession();
  const [theme, setTheme] = useTheme();
  const owner = session.user.role === 'owner';
  // Settings is the business's: only Owners see it.
  const items: ToolbarItem[] = [
    { href: '/me/signature', label: 'My settings', also: ['/me'] },
    ...(owner ? [settingsItem('/settings/domain', true, null, 'Settings')] : []),
  ];
  return (
    <Toolbar
      brand={<InboxBrand />}
      items={items}
      path={path}
      end={
        <>
          <PanelButtons />
          <button type="button" class="app-bar__link app-bar__button" title="A new note" aria-label="New note"
                  onClick={quickNote}><Ic name="pencil" /> Note</button>
          {!HUB && <span class="app-bar__who">{session.user.name || session.user.email}</span>}
          <button type="button" class="app-bar__link app-bar__button" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                  aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}>
            <Ic name={theme === 'dark' ? 'sun' : 'moon'} />
          </button>
          {!HUB && <button type="button" class="app-bar__link app-bar__button" onClick={() => void signOut()}>Sign out</button>}
        </>
      }
    />
  );
}

/** One screen. `left` replaces the usual "what to do next". */
export function Screen({ path, left, children }: { path: string; left?: PanelContent; children: ComponentChildren }) {
  const main = useRef<HTMLElement>(null);
  useEffect(() => main.current?.scrollTo(0, 0), [path]);
  return (
    <div class="shell shell--app">
      <AppBar />
      <Workspace left={left ?? { title: 'What to do next', body: <NextSteps /> }} rail={<Rail path={path} />}>
        <main class="content" ref={main}><div class="content__page">{children}</div></main>
      </Workspace>
      <ContactsWindow />
      <UnlockHost />
    </div>
  );
}

// ---------------------------------------------------------------------------- the toolbar

/** New mail in everyone's Inbox folders, for the Mail button: the mail screen keeps it current. */
let unread = 0;
const unreadListeners = new Set<() => void>();
export function setUnread(count: number): void {
  if (count === unread) return;
  unread = count;
  unreadListeners.forEach((l) => l());
}

/** Where each tool was last left (folder, week, folder of files), so going back lands there. */
const KEY = 'ib_last_';
export function rememberPlace(tool: 'mail' | 'calendar' | 'files' | 'notes', address: string): void {
  try { sessionStorage.setItem(KEY + tool, address); } catch { /* private mode: no memory */ }
}
function lastPlace(tool: 'mail' | 'calendar' | 'files' | 'notes', fallback: string): string {
  try { return sessionStorage.getItem(KEY + tool) || fallback; } catch { return fallback; }
}

const FILES = true;

/** Passwords, when StudioHub has it and gives it to this person: is their vault set up? (Inbox
 * can't see the passwords themselves: only the person's own device can read their vault.) */
type Vault = { setUp: boolean } | null;
let vaultStatus: Promise<Vault> | null = null;
function passwordsStatus(): Promise<Vault> {
  if (!HUB) return Promise.resolve(null);
  vaultStatus ??= fetch('/passwords/api/v1/me', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    .then((r) => (r.ok ? r.json() : null))
    .then((me: { vault?: { set_up?: boolean } } | null) => (me && me.vault ? { setUp: !!me.vault.set_up } : null))
    .catch(() => null);
  return vaultStatus;
}

function Rail({ path }: { path: string }) {
  const [count, setCount] = useState(unread);
  const [vault, setVault] = useState<Vault>(null);
  const contacts = useContactsOpen();
  useEffect(() => { void passwordsStatus().then(setVault); }, []);
  useEffect(() => {
    const l = () => setCount(unread);
    unreadListeners.add(l);
    return () => { unreadListeners.delete(l); };
  }, []);
  const on = (tool: string) => path === `/${tool}` || path.startsWith(`/${tool}/`);
  return (
    <ToolRail label="Mail, contacts, calendar, files, notes and passwords" items={[
      { href: on('mail') ? '/mail' : lastPlace('mail', '/mail'), label: 'Mail', icon: <MailIcon />, count, active: on('mail') },
      { href: '/contacts', label: 'Contacts', icon: <ContactsIcon />, active: contacts },
      { href: on('calendar') ? '/calendar' : lastPlace('calendar', '/calendar'), label: 'Calendar', icon: <CalendarIcon />, active: on('calendar') },
      ...(FILES ? [{ href: on('files') ? '/files' : lastPlace('files', '/files'), label: 'Files', icon: <FilesIcon />, active: on('files') }] : []),
      { href: on('notes') ? '/notes' : lastPlace('notes', '/notes'), label: 'Notes', icon: <NotesIcon />, active: on('notes') },
      ...(vault ? [{
        href: '/passwords', label: 'Passwords',
        icon: <span class={`rail-mark${vault.setUp ? '' : ' rail-mark--todo'}`} title={vault.setUp ? undefined : 'Set up your vault'}><PasswordsIcon /></span>,
      }] : []),
    ]} />
  );
}

function NextSteps() {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  return (
    <ul class="next-list">
      {!session.mailbox && owner && (
        <li class="next next--now"><Link href="/settings/domain" class="next__link"><strong>Choose your email domain</strong><span>Then your mailbox is made</span></Link></li>
      )}
      {session.mailbox && <li class="next"><Link href="/mail" class="next__link"><strong>Read your mail</strong><span>{session.mailbox.address}</span></Link></li>}
      {session.mailbox && <li class="next"><Link href="/me/phones" class="next__link"><strong>Add your phone</strong><span>Mail on your phone too</span></Link></li>}
      {owner && <li class="next"><Link href="/settings/mailboxes" class="next__link"><strong>Mailboxes</strong><span>Everyone's, and shared ones</span></Link></li>}
    </ul>
  );
}
