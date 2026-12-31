/** The signed-in layout: the app bar across the top, then the current screen, with what to do
 * next (or the folders, calendars or files of the tool you're in) on the left, and Mail, Contacts,
 * Calendar, Files, Notes and My Vault on the toolbar down the right. */

import { UnlockHost } from '../crypto/unlock';
import {
  Menu, MenuAction, MenuLink, PanelButtons, ToolRail, Toolbar, Workspace, openDrawer, settingsItem, useTheme, type PanelContent, type ToolbarItem,
} from '@studioapps/ui';
import type { ComponentChildren } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { BASE, HUB, Link, OWNER, match, navigate, ownerPath, usePath } from '../router';
import { useSession } from '../session';
import { api, sizeText } from '../api';
import { onReachable, reachable } from '../reach';
import { UpdateNotice } from '../update';
import { CalendarIcon, ContactsIcon, FilesIcon, Ic, MailIcon, NotesIcon, VaultIcon } from '../icons';
import { CalendarScreen } from './Calendar';
import { ContactsWindow, closeContacts, openContacts, useContactsOpen } from './Contacts';
import { FilesScreen } from './Files';
import { NotesScreen } from './Notes';
import { MailScreen } from './Mail';
import { MySettings } from './MySettings';
import { SettingsScreen } from './Settings';
import { VaultScreen } from './Vault';
import { Appearance, PaletteIcon } from './Appearance';
import { SettingsHelp } from './Help';
import { badge, usePhone } from '../phone';

/** The screen before Contacts was asked for, to stay on while its window opens. */
let before = '/mail';

export function Shell() {
  const raw = usePath();
  const { session } = useSession();
  useEffect(() => {
    if (raw === '/') navigate(session.mailbox ? '/mail' : session.user.role === 'owner' ? ownerPath('domain') : '/mail', { replace: true });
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
  // Contacts belongs to the screen it was opened over: going to another one closes it.
  const area = path.split('/')[1];
  const wasIn = useRef(area);
  useEffect(() => {
    if (wasIn.current !== area) closeContacts();
    wasIn.current = area;
  }, [area]);

  if (path === '/mail' || match('/mail/:box', path)) {
    return <MailScreen box={match('/mail/:box', path)?.box ?? null} />;
  }
  if (path === '/calendar') return <CalendarScreen />;
  if (path === '/files' || path.startsWith('/files/')) return <FilesScreen path={path} />;
  if (path === '/notes' || path.startsWith('/notes/')) return <NotesScreen path={path} />;
  if (path === '/vault' || path.startsWith('/vault/')) return <VaultScreen path={path} />;
  if (path === OWNER || path.startsWith(OWNER + '/')) {
    return <SettingsScreen path={path} address={path + query} />;
  }
  if (path.startsWith('/settings') || path.startsWith('/owner')) {
    navigate(ownerPath(path) + query, { replace: true });  // an older address, or the other mode's
    return null;
  }
  if (path.startsWith('/me')) {
    // Beside the tabs, what the open one is for and why.
    return (
      <Screen path={path} left={session.mailbox ? { title: 'Help', body: <SettingsHelp path={path} /> } : undefined}>
        <MySettings address={path + query} />
      </Screen>
    );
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

/** `left`: the side panel's name, for the button that opens it on a phone. */
export function AppBar({ left }: { left: string }) {
  const path = usePath();
  const phone = usePhone();
  const { session, signOut } = useSession();
  const [, setTheme] = useTheme();
  const [appearance, setAppearance] = useState(false);
  // What's showing now: Appearance (look.js) can change it too, so follow the page itself.
  const [, redraw] = useState(0);
  useEffect(() => {
    const changed = () => redraw((n) => n + 1);
    window.addEventListener('studiolook', changed);
    return () => window.removeEventListener('studiolook', changed);
  }, []);
  const theme = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  const owner = session.user.role === 'owner';
  // The business's own area: only Owners see it.
  const items: ToolbarItem[] = [
    { href: '/me/signature', label: 'My settings', also: ['/me'] },
    ...(owner ? [HUB ? settingsItem(ownerPath('domain'), true, null, 'Settings') : { href: ownerPath('people'), label: 'Owner', also: [OWNER] }] : []),
  ];
  const name = session.user.name || session.user.email;
  const swap = () => setTheme(theme === 'dark' ? 'light' : 'dark');
  const box = appearance && <Appearance onClose={() => setAppearance(false)} />;
  if (phone) {
    // One row: the side panel's button, the name, and everything else behind the person's initials.
    return (
      <>
        <Toolbar
          brand={<>
            <button type="button" class="phone-bar__button" aria-label={left} title={left} onClick={() => openDrawer('left')}>
              <Ic name={left === 'Help' ? 'question' : 'menu'} />
            </button>
            <InboxBrand />
          </>}
          items={[]}
          path={path}
          end={
            <Menu align="right" path={path} buttonClass="phone-bar__who" label={<><span class="sr-only">Menu: </span><span class="avatar">{initials(name)}</span></>}>
              <p class="phone-bar__name"><strong>{name}</strong>{session.mailbox && <span>{session.mailbox.address}</span>}</p>
              <MenuLink href="/me/signature" label="My settings" />
              {owner && <MenuLink href={ownerPath(HUB ? 'domain' : 'people')} label={HUB ? 'Settings' : 'Owner'} />}
              <MenuAction label={theme === 'dark' ? 'Light mode' : 'Dark mode'} onClick={swap} />
              {!HUB && <MenuAction label="Appearance" onClick={() => setAppearance(true)} />}
              {!HUB && <MenuLink href="/me/account" label="Account" />}
              {!HUB && <MenuAction label="Sign out" onClick={() => void signOut()} />}
            </Menu>
          }
        />
        {box}
      </>
    );
  }
  return (
    <>
    <Toolbar
      brand={<InboxBrand />}
      items={items}
      path={path}
      end={
        <>
          <PanelButtons />
          <button type="button" class="app-bar__link app-bar__button" onClick={swap}
                  aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}>
            <Ic name={theme === 'dark' ? 'sun' : 'moon'} />
          </button>
          {!HUB && (
            <button type="button" class="app-bar__link app-bar__button" onClick={() => setAppearance(true)}
                    aria-label="Appearance" title="Appearance: colours, text size and buttons">
              <PaletteIcon />
            </button>
          )}
          {!HUB && (
            <Menu label={name} align="right" path={path}>
              {session.mailbox && <MenuLink href="/me/account" label="Account" />}
              <MenuAction label="Sign out" onClick={() => void signOut()} />
            </Menu>
          )}
        </>
      }
    />
    {box}
    </>
  );
}

/** "Olive Owner" → "OO"; an address → its first letter. */
function initials(name: string): string {
  const words = name.split('@')[0]!.trim().split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] ?? '?') + (words.length > 1 ? words[words.length - 1]![0] : '')).toUpperCase();
}

/** One screen. `left` replaces the usual "what to do next"; `status` is what the screen says in the status bar. */
export function Screen({ path, left, status, children }: { path: string; left?: PanelContent; status?: ComponentChildren; children: ComponentChildren }) {
  const main = useRef<HTMLElement>(null);
  const panel = left ?? { title: 'What to do next', body: <NextSteps /> };
  useEffect(() => main.current?.scrollTo(0, 0), [path]);
  // On a phone: choosing something in the side panel closes it, and the open tab slides into view.
  const at = path + location.search;
  useEffect(() => {
    openDrawer(null);
    main.current?.querySelector('.ui-tab.is-active')?.scrollIntoView({ inline: 'center', block: 'nearest' });
  }, [at]);
  return (
    <div class="shell shell--app">
      <AppBar left={panel.title} />
      <Workspace left={panel} rail={<Rail path={path} />}>
        <main class="content" ref={main}><div class="content__page">{children}</div></main>
      </Workspace>
      <StatusBar>{status}</StatusBar>
      <ContactsWindow />
      <UnlockHost />
      <UpdateNotice />
    </div>
  );
}

// ---------------------------------------------------------------------------- the status bar

const VERSION: string = (window as unknown as { __VERSION__?: string }).__VERSION__ ?? '';

/** Storage used, mail and files together: read once, then every five minutes, shared by every screen. */
type Storage = { used: number; limit: number };
let storage: Storage | null = null;
let storageRead = 0;
const storageListeners = new Set<() => void>();
function useStorage(): Storage | null {
  const [, redraw] = useState(0);
  useEffect(() => {
    const l = () => redraw((n) => n + 1);
    storageListeners.add(l);
    if (Date.now() - storageRead > 5 * 60_000) {
      storageRead = Date.now();
      api<{ storage?: Storage }>('/files/spaces')
        .then((r) => { storage = r.storage ?? null; storageListeners.forEach((f) => f()); })
        .catch(() => { storageRead = 0; });
    }
    return () => { storageListeners.delete(l); };
  }, []);
  return storage;
}

function useOnline(): boolean {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => { window.removeEventListener('online', on); window.removeEventListener('offline', off); };
  }, []);
  return online;
}

/** Whether Inbox is answering: the computer can be online and the server still out of reach. */
function useReachable(): boolean {
  const [yes, setYes] = useState(reachable);
  useEffect(() => onReachable(() => setYes(reachable())), []);
  return yes;
}

/** The line along the bottom: where the app ends. Connection, what this screen holds, storage, version. */
function StatusBar({ children }: { children?: ComponentChildren }) {
  const online = useOnline();
  const answering = useReachable();
  const used = useStorage();
  const share = used && used.limit ? used.used / used.limit : 0;
  return (
    <footer class="status-bar">
      <span class={`status-bar__item status-bar__conn${online && answering ? '' : ' is-off'}`}>
        <i aria-hidden="true" />{!online ? 'Offline: changes wait until you’re back' : answering ? 'Connected' : 'Reconnecting…'}
      </span>
      {children && <span class="status-bar__item status-bar__here">{children}</span>}
      <span class="status-bar__end">
        {used && used.limit > 0 && (
          <span class={`status-bar__item${share > 0.9 ? ' is-full' : ''}`} title="Mail and files together">
            {sizeText(used.used)} of {sizeText(used.limit)} used
          </span>
        )}
        {VERSION && <span class="status-bar__item">Inbox {VERSION}</span>}
      </span>
    </footer>
  );
}

// ---------------------------------------------------------------------------- the toolbar

/** New mail in everyone's Inbox folders, for the Mail button: the mail screen keeps it current. */
let unread = 0;
const unreadListeners = new Set<() => void>();
export function setUnread(count: number): void {
  if (count === unread) return;
  unread = count;
  badge(count);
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

function Rail({ path }: { path: string }) {
  const [count, setCount] = useState(unread);
  const contacts = useContactsOpen();
  useEffect(() => {
    const l = () => setCount(unread);
    unreadListeners.add(l);
    return () => { unreadListeners.delete(l); };
  }, []);
  const on = (tool: string) => path === `/${tool}` || path.startsWith(`/${tool}/`);
  return (
    // Contacts is open over a screen: pressing that screen's own button closes it. (Going to another
    // one closes it too, once there: Shell. Closing it first would take the phone's history back a step.)
    <div class="rail-wrap" onClickCapture={(e) => {
      const link = (e.target as HTMLElement).closest('a');
      if (contacts && link && link.pathname.slice(BASE.length).split('/')[1] === path.split('/')[1]) closeContacts();
    }}>
    <ToolRail label="Mail, contacts, calendar, files, notes and My Vault" items={[
      { href: on('mail') ? '/mail' : lastPlace('mail', '/mail'), label: 'Mail', icon: <MailIcon />, count, active: on('mail') },
      { href: '/contacts', label: 'Contacts', icon: <ContactsIcon />, active: contacts },
      { href: on('calendar') ? '/calendar' : lastPlace('calendar', '/calendar'), label: 'Calendar', icon: <CalendarIcon />, active: on('calendar') },
      ...(FILES ? [{ href: on('files') ? '/files' : lastPlace('files', '/files'), label: 'Files', icon: <FilesIcon />, active: on('files') }] : []),
      { href: on('notes') ? '/notes' : lastPlace('notes', '/notes'), label: 'Notes', icon: <NotesIcon />, active: on('notes') },
      { href: '/vault', label: 'My Vault', icon: <VaultIcon />, active: on('vault') },
    ].map((i) => (contacts && i.href !== '/contacts' ? { ...i, active: false } : i))} />
    </div>
  );
}

function NextSteps() {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  return (
    <ul class="next-list">
      {!session.mailbox && owner && (
        <li class="next next--now"><Link href={ownerPath('domain')} class="next__link"><strong>Choose your email domain</strong><span>Then your mailbox is made</span></Link></li>
      )}
      {session.mailbox && <li class="next"><Link href="/mail" class="next__link"><strong>Read your mail</strong><span>{session.mailbox.address}</span></Link></li>}
      {session.mailbox && <li class="next"><Link href="/me/phones" class="next__link"><strong>Add your phone</strong><span>Mail on your phone too</span></Link></li>}
      {owner && <li class="next"><Link href={ownerPath('mailboxes')} class="next__link"><strong>Mailboxes</strong><span>Everyone's, and shared ones</span></Link></li>}
    </ul>
  );
}
