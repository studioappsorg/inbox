/**
 * Mail: folders on the left, one page of messages in the middle, and messages read and written
 * in windows docked over the list, as in ProtonMail (windows.tsx): the list stays where it was.
 */

import { Ic, type IconName } from '../icons';
import { Badge, Button, EmptyState, Field, Modal, Notice, Select, ServerPages, openDrawer, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import {
  api, apiUrl, sizeText, when, who, LABEL_COLOURS,
  type Attachment, type EmailAddress, type Folder, type Label, type LabelColour, type MessageDetail, type MessagePage, type MyBox, type Summary,
} from '../api';
import { navigate, ownerPath, usePath } from '../router';
import { useSession } from '../session';
import { useThemeColours, type ThemeColours } from '../look';
import { reachable } from '../reach';
import { describe, passing, useAction, useLoad } from '../ui';
import { Compose, type ComposeStart } from './Compose';
import { forgetContacts } from './Contacts';
import { InvitationCard } from '../calendar/InvitationCard';
import { SaveToFiles } from '../files/Save';
import { openSealed } from '../crypto/unlock';
import type { Opened } from '../crypto/pgp';
import { Screen, rememberPlace, setUnread } from './Shell';
import { MailWindow, nextPlace, type Place } from '../windows';

const ROW = 52;
const TO_SEND = 'ib_email_files';

/** Files → Email it: the ids wait in this tab's storage while Mail opens. */
export function emailFiles(ids: string[]): void {
  try { sessionStorage.setItem(TO_SEND, JSON.stringify(ids)); } catch { /* private mode: nothing to keep */ }
  navigate('/mail');
}

const TO_WRITE = 'ib_write_to';

/** Write to someone, from Contacts: the mail screen opens a new message to them. */
export function emailTo(box: string, to: string): void {
  try { sessionStorage.setItem(TO_WRITE, JSON.stringify({ box, to })); } catch { /* private mode */ }
  navigate(`/mail/${encodeURIComponent(box)}`);
  writeListeners.forEach((l) => l()); // the mail screen may be open already, under Contacts
}
const writeListeners = new Set<() => void>();

function takeWriteTo(): { box: string; to: string } | null {
  try {
    const raw = sessionStorage.getItem(TO_WRITE);
    sessionStorage.removeItem(TO_WRITE);
    const got: unknown = raw ? JSON.parse(raw) : null;
    if (got && typeof got === 'object' && typeof (got as { to?: unknown }).to === 'string') return got as { box: string; to: string };
  } catch { /* nothing waiting */ }
  return null;
}

function takeFilesToSend(): string[] {
  try {
    const raw = sessionStorage.getItem(TO_SEND);
    sessionStorage.removeItem(TO_SEND);
    const ids: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(ids) ? ids.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

/** An open window: a message being read, or one being written. */
type Win = { key: number; place: Place } & (
  | { kind: 'read'; box: string; id: string; order: string[] }
  /** `draft`: the draft it's saved as now. */
  | { kind: 'write'; start: ComposeStart; draft?: string }
);

/** The open windows, newest on top. Opening what's already open brings it to the front. */
function useWindows() {
  const [wins, setWins] = useState<Win[]>([]);
  const counter = useRef(0);
  const next = () => ++counter.current;
  const front = (key: number) =>
    setWins((ws) => {
      const top = Math.max(0, ...ws.map((w) => w.place.z));
      return ws.map((w) => (w.key === key && w.place.z !== top ? { ...w, place: { ...w.place, z: next() } } : w));
    });
  const read = (box: string, id: string, order: string[]) =>
    setWins((ws) => {
      const open = ws.find((w) => w.kind === 'read' && w.box === box && w.id === id);
      if (open) return ws.map((w) => (w === open ? { ...w, order, place: { ...w.place, z: next() } } : w));
      return [...ws, { key: next(), kind: 'read', box, id, order, place: nextPlace(ws.map((w) => w.place), counter.current) }];
    });
  const write = (start: ComposeStart) =>
    setWins((ws) => {
      const open = start.draft ? ws.find((w) => w.kind === 'write' && (w.draft ?? w.start.draft) === start.draft) : undefined;
      if (open) return ws.map((w) => (w === open ? { ...w, place: { ...w.place, z: next() } } : w));
      return [...ws, { key: next(), kind: 'write', start, place: nextPlace(ws.map((w) => w.place), counter.current) }];
    });
  const show = (key: number, id: string) => setWins((ws) => ws.map((w) => (w.key === key && w.kind === 'read' ? { ...w, id } : w)));
  const saved = (key: number, draft: string) => setWins((ws) => ws.map((w) => (w.key === key && w.kind === 'write' ? { ...w, draft } : w)));
  const close = (key: number) => setWins((ws) => ws.filter((w) => w.key !== key));
  return { wins, front, read, write, show, saved, close };
}

interface Filters { q: string; label: string; unread: boolean; flagged: boolean; attachments: boolean }
const NO_FILTERS: Filters = { q: '', label: '', unread: false, flagged: false, attachments: false };

export function MailScreen({ box }: { box: string | null }) {
  const path = usePath();
  const { session } = useSession();
  const [boxes, reloadBoxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const [again, setAgain] = useState(0);
  const windows = useWindows();
  const setComposing = windows.write;
  const [newFolder, setNewFolder] = useState(false);
  const [editFolder, setEditFolder] = useState<Folder | null>(null);
  const [labelBox, setLabelBox] = useState<Label | 'new' | null>(null);
  const refresh = () => {
    reloadBoxes();
    setAgain((n) => n + 1);
  };

  const all = boxes.state === 'ready' ? boxes.data.data : [];
  const current = all.find((b) => b.id === box) ?? all[0] ?? null;
  // Email it, from Files: the files wait here until the mail screen is ready to write.
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    const l = () => setAsked((n) => n + 1);
    writeListeners.add(l);
    return () => { writeListeners.delete(l); };
  }, []);
  useEffect(() => {
    if (!current) return;
    const waiting = takeFilesToSend();
    if (waiting.length) setComposing({ box: current.id, files: waiting });
    const writeTo = takeWriteTo();
    if (writeTo) setComposing({ box: all.some((b) => b.id === writeTo.box) ? writeTo.box : current.id, to: writeTo.to });
  }, [current?.id, asked]);
  const params = new URLSearchParams(location.search);
  const folderParam = params.get('folder');
  const label = current?.labels.find((l) => l.id === params.get('label')) ?? null;
  const inbox = current?.folders.find((f) => f.role === 'inbox') ?? current?.folders[0] ?? null;
  const folder = label ? null
    : current?.folders.find((f) => f.id === folderParam) ?? (folderParam === 'all' ? null : inbox);

  // From a notification: the email it was about opens, and the address is left as it was.
  const fromNotice = params.get('message');
  useEffect(() => {
    if (!fromNotice || !current || current.id !== box) return;
    windows.read(current.id, fromNotice, []);
    navigate(path, { replace: true });
    refresh();
  }, [fromNotice, current?.id]);

  useLive(current?.id ?? null, refresh);
  const unread = all.reduce((n, b) => n + (b.folders.find((f) => f.role === 'inbox')?.unread ?? 0), 0);
  useEffect(() => setUnread(unread), [unread]);
  useEffect(() => rememberPlace('mail', path + location.search));

  const open = (b: MyBox, f: Folder | null) => navigate(`/mail/${b.id}?folder=${f ? f.id : 'all'}`);
  const openLabel = (b: MyBox, l: Label) => navigate(`/mail/${b.id}?label=${l.id}`);
  const left: PanelContent = {
    title: 'Folders',
    count: unread,
    body: (
      <div class="folders">
        <Button variant="primary" onClick={() => { if (current) { openDrawer(null); setComposing({ box: current.id }); } }} disabled={!current}><Ic name="pencil" /> New message</Button>
        {all.map((b) => (
          <section key={b.id} class="folders__box">
            {all.length > 1 && <h3 class="side-title" title={b.address}>{b.shared ? `${b.name || b.address} (shared)` : 'Mine'}</h3>}
            <ul>
              {b.folders.map((f) => (
                <li key={f.id} style={f.depth ? { paddingLeft: `${Math.min(f.depth, 6) * 16}px` } : undefined}>
                  <a href="#" class={`folder${current?.id === b.id && folder?.id === f.id ? ' is-active' : ''}`}
                     title={f.depth ? f.label : undefined}
                     onClick={(e) => { e.preventDefault(); open(b, f); }}>
                    <span class="folder__name">{folderIcon(f.role)} {f.name}</span>
                    {f.unread > 0 && f.role !== 'sent' && f.role !== 'trash' && <span class="folder__count">{f.unread}</span>}
                  </a>
                  {!f.role && current?.id === b.id && (
                    <button type="button" class="folder__edit" aria-label={`Rename or delete ${f.name}`} onClick={() => setEditFolder(f)}>⋯</button>
                  )}
                </li>
              ))}
            </ul>
            {current?.id === b.id && <button type="button" class="link-button" onClick={() => setNewFolder(true)}>+ New folder</button>}
            {(b.labels.length > 0 || current?.id === b.id) && <h3 class="side-title side-title--labels">Labels</h3>}
            {b.labels.length > 0 && (
              <ul>
                {b.labels.map((l) => (
                  <li key={l.id}>
                    <a href="#" class={`folder${current?.id === b.id && label?.id === l.id ? ' is-active' : ''}`}
                       onClick={(e) => { e.preventDefault(); openLabel(b, l); }}>
                      <span class="folder__name"><span class={`label-dot label--${l.colour}`} aria-hidden="true" /> {l.name}</span>
                    </a>
                    {current?.id === b.id && (
                      <button type="button" class="folder__edit" aria-label={`Change or delete the label ${l.name}`} onClick={() => setLabelBox(l)}>⋯</button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {current?.id === b.id && <button type="button" class="link-button" onClick={() => setLabelBox('new')}>+ New label</button>}
          </section>
        ))}
      </div>
    ),
  };

  if (boxes.state === 'error') {
    return (
      <Screen path={path}>
        {session.user.role === 'owner' && !session.mailbox
          ? <EmptyState title="No mailbox yet" action={<Button variant="primary" onClick={() => navigate(ownerPath('domain'))}>Choose your domain</Button>}>
              <p>Choose your email domain and your mailbox is made straight away.</p>
            </EmptyState>
          : <Notice tone="error">{boxes.error}</Notice>}
      </Screen>
    );
  }
  const write = () => { if (current) { openDrawer(null); setComposing({ box: current.id }); } };
  const status = label ? `Label: ${label.name}`
    : folder ? `${folder.name}: ${folder.total === 1 ? '1 message' : `${folder.total} messages`}${folder.unread && folder.role !== 'sent' ? `, ${folder.unread} unread` : ''}`
    : current ? 'All mail' : null;
  return (
    <Screen path={path} left={left} status={status}>
      {current && (
        <MessageList key={`${current.id}:${label ? `label:${label.id}` : folder?.id ?? 'all'}`} box={current} folder={folder} label={label}
                     again={again} onChanged={refresh}
                     onCompose={setComposing} onRead={(id, order) => windows.read(current.id, id, order)} />
      )}
      {boxes.state === 'loading' && <p class="muted">Loading…</p>}
      {current && <button type="button" class="btn btn--primary phone-write" onClick={write}><Ic name="pencil" /> Write</button>}
      {windows.wins.map((w) => {
        const docked = { place: w.place, onFront: () => windows.front(w.key) };
        if (w.kind === 'write') {
          return <Compose key={w.key} start={w.start} boxes={all} {...docked} onDraft={(id) => windows.saved(w.key, id)}
                          onClose={(sent) => { windows.close(w.key); if (sent) refresh(); }} />;
        }
        const b = all.find((x) => x.id === w.box);
        return b ? (
          <Reader key={w.key} box={b} id={w.id} order={w.order} {...docked} onOpen={(id) => windows.show(w.key, id)} onChanged={refresh}
                  onClose={() => { windows.close(w.key); refresh(); }} onCompose={setComposing} />
        ) : null;
      })}
      {newFolder && current && <FolderBox box={current} onClose={(made) => { setNewFolder(false); if (made) refresh(); }} />}
      {editFolder && current && (
        <FolderBox box={current} folder={editFolder} onClose={(changed) => {
          setEditFolder(null);
          if (changed) { refresh(); open(current, inbox); }
        }} />
      )}
      {labelBox && current && (
        <LabelBox box={current} label={labelBox === 'new' ? undefined : labelBox} onClose={(changed, gone) => {
          setLabelBox(null);
          if (changed) refresh();
          if (gone && label?.id === gone) open(current, inbox);
        }} />
      )}
    </Screen>
  );
}

function folderIcon(role: string | null) {
  const name = ({ inbox: 'inbox', drafts: 'drafts', sent: 'sent', archive: 'archive', junk: 'junk', trash: 'trash' } as Record<string, IconName>)[role ?? ''] ?? 'folder';
  return <Ic name={name} />;
}

/** New mail as it arrives, from the mail server's change notices. Whenever those stop (the computer
 * slept, the connection changed, Inbox restarted) it asks every 30 seconds instead, and each time
 * tries to get them back. */
function useLive(box: string | null, onChange: () => void) {
  const change = useRef(onChange);
  change.current = onChange;
  useEffect(() => {
    if (!box) return;
    let timer = 0;
    let soon = 0;
    let heard = 0;
    let source: EventSource | null = null;
    const listen = () => {
      const s = new EventSource(apiUrl(`/mail/${box}/events`), { withCredentials: true });
      const alive = () => { heard = Date.now(); };
      alive();
      s.addEventListener('open', alive);
      s.addEventListener('ping', alive); // every 30 seconds
      s.addEventListener('state', () => {
        alive();
        window.clearTimeout(timer);
        timer = window.setTimeout(() => change.current(), 400);
      });
      s.onerror = () => {
        s.close();
        if (source === s) source = null;
      };
      source = s;
    };
    const check = () => {
      // After sleep a connection can look open and be dead: three pings missed.
      if (source && Date.now() - heard > 95_000) {
        source.close();
        source = null;
      }
      if (source && reachable()) return;
      change.current();
      if (!source) listen();
    };
    // Back at the computer, or back online: a moment for the network, then look straight away.
    const back = () => {
      if (document.visibilityState !== 'visible') return;
      window.clearTimeout(soon);
      soon = window.setTimeout(check, 1500);
    };
    listen();
    const poll = window.setInterval(check, 30_000);
    window.addEventListener('online', back);
    document.addEventListener('visibilitychange', back);
    return () => {
      source?.close();
      window.clearInterval(poll);
      window.clearTimeout(timer);
      window.clearTimeout(soon);
      window.removeEventListener('online', back);
      document.removeEventListener('visibilitychange', back);
    };
  }, [box]);
}

function MessageList({ box, folder, label, again, onChanged, onCompose, onRead }: {
  box: MyBox; folder: Folder | null; label: Label | null; again: number; onChanged: () => void; onCompose: (start: ComposeStart) => void;
  onRead: (id: string, order: string[]) => void;
}) {
  const [typed, setTyped] = useState('');
  const start = { ...NO_FILTERS, label: label?.id ?? '' };
  const [filters, setFilters] = useState<Filters>(start);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [shown, setShown] = useState<Summary[]>([]);
  const [busy, error, run] = useAction();
  // Which page of which list was last asked for, and which one is showing.
  const asked = useRef('');
  const have = useRef('');
  const searching = Boolean(filters.q || filters.unread || filters.flagged || filters.attachments || (filters.label && !label));
  const byId = useMemo(() => new Map(box.labels.map((l) => [l.id, l])), [box.labels]);
  const filterLabel = byId.get(filters.label) ?? null;

  const query = useMemo(() => {
    const q = new URLSearchParams();
    if (folder && !filters.q && !filters.label) q.set('folder', folder.id); // a search looks everywhere
    if (filters.q) q.set('q', filters.q);
    if (filters.label) q.set('label', filters.label);
    if (filters.unread) q.set('unread', '1');
    if (filters.flagged) q.set('flagged', '1');
    if (filters.attachments) q.set('attachments', '1');
    return q.toString();
  }, [folder?.id, filters]);

  const act = (body: Record<string, unknown>) =>
    run(async () => {
      await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [...selected], ...body });
      setSelected(new Set());
      onChanged();
    });
  const moveTargets = box.folders.filter((f) => f.id !== folder?.id && f.role !== 'drafts');
  const chosen = shown.filter((m) => selected.has(m.id));
  const all = shown.length > 0 && shown.every((m) => selected.has(m.id));
  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  return (
    <div class="mail">
      <header class="page-header">
        <div>
          <h1>
            {filters.q ? `Searching for “${filters.q}”${filterLabel ? ` in ${filterLabel.name}` : ''}`
              : filterLabel ? <><span class={`label-dot label--${filterLabel.colour}`} aria-hidden="true" /> {filterLabel.name}</>
              : folder ? folder.label : 'All mail'}
          </h1>
          <p class="muted">{box.address}{box.shared ? ' (shared)' : ''}</p>
        </div>
        <div class="page-header__actions">
          {(folder?.role === 'trash' || folder?.role === 'junk') && folder.total > 0 && (
            <Button busy={busy} onClick={() => {
              if (confirm(`Delete everything in ${folder.name} for good?`)) void run(async () => { await api(`/mail/${box.id}/folders/${folder.id}/empty`, 'POST'); onChanged(); });
            }}>Empty {folder.name}</Button>
          )}
        </div>
      </header>
      <form class="toolbar mail__search" onSubmit={(e) => { e.preventDefault(); setFilters({ ...filters, q: typed.trim() }); }}>
        <input class="search" type="search" placeholder="Search your mail" value={typed} onInput={(e) => setTyped(e.currentTarget.value)} aria-label="Search" />
        <Button type="submit">Search</Button>
        {box.labels.length > 0 && (
          <select class="mail__label-filter" value={filters.label} aria-label="Only mail with the label"
                  onChange={(e) => setFilters({ ...filters, label: e.currentTarget.value })}>
            <option value="">Any label</option>
            {box.labels.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </select>
        )}
        <label class="check check--inline"><input type="checkbox" checked={filters.unread} onChange={(e) => setFilters({ ...filters, unread: e.currentTarget.checked })} /> Unread</label>
        <label class="check check--inline"><input type="checkbox" checked={filters.flagged} onChange={(e) => setFilters({ ...filters, flagged: e.currentTarget.checked })} /> Starred</label>
        <label class="check check--inline"><input type="checkbox" checked={filters.attachments} onChange={(e) => setFilters({ ...filters, attachments: e.currentTarget.checked })} /> Attachments</label>
        {searching && <button type="button" class="link-button" onClick={() => { setTyped(''); setFilters(start); }}>Clear</button>}
      </form>
      <div class={`mail__bulk${selected.size ? ' is-on' : ''}`} aria-live="polite">
        <label class="check check--inline">
          <input type="checkbox" checked={all} aria-label="Select all on this page"
                 onChange={() => setSelected(all ? new Set() : new Set(shown.map((m) => m.id)))} />
          {selected.size ? `${selected.size} selected` : 'Select'}
        </label>
        {selected.size > 0 && (
          <>
            <Button busy={busy} onClick={() => void act({ seen: true })}>Mark read</Button>
            <Button busy={busy} onClick={() => void act({ seen: false })}>Mark unread</Button>
            <Button busy={busy} onClick={() => void act({ flagged: true })}><Ic name="star" /> Star</Button>
            <select class="mail__move" value="" aria-label="Move to" onChange={(e) => { const to = e.currentTarget.value; if (to) void act({ move_to: to }); }}>
              <option value="">Move to…</option>
              {moveTargets.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
            </select>
            {box.labels.length > 0 && (
              <select class="mail__move" value="" aria-label="Label" onChange={(e) => {
                const [how, id] = e.currentTarget.value.split(':');
                if (id) void act(how === 'add' ? { add_labels: [id] } : { remove_labels: [id] });
              }}>
                <option value="">Label…</option>
                <optgroup label="Add">
                  {box.labels.filter((l) => !chosen.every((m) => m.labels.includes(l.id)))
                    .map((l) => <option key={l.id} value={`add:${l.id}`}>{l.name}</option>)}
                </optgroup>
                {chosen.some((m) => m.labels.length > 0) && (
                  <optgroup label="Take off">
                    {box.labels.filter((l) => chosen.some((m) => m.labels.includes(l.id)))
                      .map((l) => <option key={l.id} value={`remove:${l.id}`}>{l.name}</option>)}
                  </optgroup>
                )}
              </select>
            )}
            {folder?.role === 'junk'
              ? <Button busy={busy} onClick={() => void act({ junk: false })}>Not junk</Button>
              : <Button busy={busy} onClick={() => void act({ junk: true })}>Junk</Button>}
            <Button variant="danger" busy={busy} onClick={() => void act({ trash: true })}>Delete</Button>
          </>
        )}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <ServerPages<Summary>
        of={`${box.id}|${query}`}
        again={again}
        row={ROW}
        head={0}
        load={async (limit, offset) => {
          const page = `${query}|${offset}`;
          asked.current = page;
          const got = await api<MessagePage>(`/mail/${box.id}/messages?${query}&limit=${Math.min(limit, 100)}&offset=${offset}`);
          have.current = page;
          setShown(got.data);
          return got;
        }}
        // A missed refresh of what's already here says nothing: the status bar does, and it's tried again.
        problem={(e) => (passing(e) && asked.current === have.current ? '' : describe(e))}
        empty={<EmptyState title={searching ? 'Nothing found' : 'Nothing here'}>{searching ? <p>Try other words, or clear the search.</p> : <p>New mail appears here as it arrives.</p>}</EmptyState>}
      >
        {(messages) => (
          <ul class="messages" role="list">
            {messages.map((m) => (
              <li key={m.id} class={`message-row${m.seen ? '' : ' is-unread'}${selected.has(m.id) ? ' is-selected' : ''}`}>
                <input type="checkbox" checked={selected.has(m.id)} onChange={() => toggle(m.id)} aria-label={`Select ${m.subject || 'message'}`} />
                <button type="button" class={`star${m.flagged ? ' is-on' : ''}`} aria-label={m.flagged ? 'Remove star' : 'Star'}
                        onClick={() => void run(async () => { await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [m.id], flagged: !m.flagged }); onChanged(); })}>
                  <Ic name="star" filled={m.flagged} />
                </button>
                <button type="button" class="message-row__open" onClick={() => {
                  if (m.draft) onCompose({ box: box.id, draft: m.id });
                  else onRead(m.id, shown.map((x) => x.id));
                }}>
                  <span class="message-row__who">{folder?.role === 'sent' || folder?.role === 'drafts' ? `To: ${who(m.to) || '(nobody yet)'}` : who(m.from) || '(unknown)'}</span>
                  <span class="message-row__text">
                    {m.labels.map((id) => byId.get(id)).filter((l): l is Label => Boolean(l))
                      .map((l) => <span key={l.id} class={`label-chip label--${l.colour}`}>{l.name}</span>)}
                    <span class="message-row__subject">{m.subject || '(no subject)'}</span>
                    <span class="message-row__preview"> {m.preview}</span>
                  </span>
                  <span class="message-row__meta">
                    {m.draft && <Badge tone="warning">Draft</Badge>}
                    {m.answered && <span title="Replied" aria-label="Replied"><Ic name="reply" /></span>}
                    {m.attachments && <span title="Has attachments" aria-label="Has attachments"><Ic name="attach" /></span>}
                    <time dateTime={m.received_at}>{when(m.received_at)}</time>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </ServerPages>
    </div>
  );
}

function Reader({ box, id, order, place, onFront, onOpen, onClose, onChanged, onCompose }: {
  box: MyBox; id: string; order: string[]; place: Place; onFront: () => void; onOpen: (id: string) => void; onClose: () => void;
  onChanged: () => void; onCompose: (start: ComposeStart) => void;
}) {
  const [remote, setRemote] = useState(false);
  const [saving, setSaving] = useState<Attachment | null>(null);
  const [headers, setHeaders] = useState<string | null>(null);
  const [message, reloadMessage] = useLoad(() => api<MessageDetail>(`/mail/${box.id}/messages/${id}${remote ? '?remote=1' : ''}`), [id, remote]);
  const [busy, error, run] = useAction();
  const at = order.indexOf(id);
  const junkFolder = box.folders.find((f) => f.role === 'junk');
  const change = (body: Record<string, unknown>, close = true) =>
    run(async () => {
      await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [id], ...body });
      if (close) onClose();
    });
  // The message showing stays until the next one has loaded (‹ ›, Show pictures), so the window
  // never empties and fills again; it only opens once there's a message to show.
  const latest = useRef<MessageDetail | null>(null);
  if (message.state === 'ready') latest.current = message.data;
  const m = latest.current;
  const stale = message.state !== 'ready';
  const relabel = (body: { add_labels?: string[]; remove_labels?: string[] }) =>
    run(async () => {
      await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [id], ...body });
      reloadMessage();
      onChanged();
    });
  const colours = useThemeColours();
  const inJunk = Boolean(m && junkFolder && m.folders.includes(junkFolder.id));
  // Contacts: which of the message's addresses are already in this mailbox's contacts (or its own).
  const [known, setKnown] = useState<Set<string> | null>(null);
  const everyone = m ? [...m.from, ...m.to, ...m.cc].map((a) => a.email.toLowerCase()) : [];
  useEffect(() => {
    if (!m) return;
    let current = true;
    const own = new Set((box.addresses ?? [box.address]).map((a) => a.toLowerCase()));
    api<{ known: string[] }>(`/contacts/${box.id}/known`, 'POST', { emails: everyone })
      .then((r) => current && setKnown(new Set([...r.known, ...own])))
      .catch(() => current && setKnown(null));
    return () => { current = false; };
  }, [m?.id, box.id]);
  const addedContact = (email: string) => {
    forgetContacts(box.id);
    setKnown((k) => new Set([...(k ?? []), email.toLowerCase()]));
  };
  // Only I can read my mail: an encrypted message is decrypted here, in the browser.
  const [opened, setOpened] = useState<{ id: string; data: Opened | null; error: string | null } | null>(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    if (!m?.encrypted) return;
    let current = true;
    openSealed(m.encrypted.url, remote)
      .then((data) => current && setOpened({ id: m.id, data, error: null }))
      .catch((e: unknown) => current && setOpened({ id: m.id, data: null, error: e instanceof Error ? e.message : String(e) }));
    return () => { current = false; };
  }, [m?.id, m?.encrypted?.url, remote, tries]);
  const plain = m?.encrypted ? (opened?.id === m.id ? opened.data : null) : null;
  const sealedError = m?.encrypted && opened?.id === m.id ? opened.error : null;
  const readable = m && (!m.encrypted || plain) ? (plain ? { ...m, html: plain.html, text: plain.text } : m) : null;
  if (!m && message.state !== 'error') return null;
  // Reply all: only when it went to someone besides you and the sender.
  const answered = new Set([...(box.addresses ?? [box.address]), ...(m?.reply_to.length ? m.reply_to : m?.from ?? []).map((a) => a.email)].map((a) => a.toLowerCase()));
  const others = Boolean(m && [...m.to, ...m.cc].some((a) => !answered.has(a.email.toLowerCase())));
  return (
    <>
    <MailWindow title={m ? m.subject || '(no subject)' : 'Message'} place={place} onFront={onFront} onClose={onClose} tools={m && (
      <>
        <button type="button" class="mail-window__button" disabled={at <= 0} onClick={() => onOpen(order[at - 1]!)} aria-label="Newer" title="Newer"><Ic name="chevron-left" /></button>
        <button type="button" class="mail-window__button" disabled={at < 0 || at >= order.length - 1} onClick={() => onOpen(order[at + 1]!)} aria-label="Older" title="Older"><Ic name="chevron-right" /></button>
        <button type="button" class="mail-window__button" onClick={() => setHeaders(m.id)} aria-label="Show full headers" title="Show full headers"><Ic name="code" /></button>
      </>
    )}>
      {m && (
        // Words while they fit; in a narrower window the last four are icons (styles.css).
        <div class="reader__actions" role="toolbar" aria-label="What to do with this message">
          <Act icon="reply" words="Reply" main disabled={stale || !readable} onClick={() => readable && onCompose({ box: box.id, reply: readable, mode: 'reply' })} />
          {others && <Act icon="reply-all" words="Reply all" disabled={stale || !readable} onClick={() => readable && onCompose({ box: box.id, reply: readable, mode: 'all' })} />}
          <Act icon="forward" words="Forward" disabled={stale || !readable} onClick={() => readable && onCompose({ box: box.id, reply: readable, mode: 'forward' })} />
          <Act more icon="star" filled={m.flagged} words={m.flagged ? 'Starred' : 'Star'} disabled={stale || busy} onClick={() => void change({ flagged: !m.flagged }, false)} />
          <Act more icon="unread" words="Mark unread" short="Unread" disabled={stale || busy} onClick={() => void change({ seen: false })} />
          <Act more icon={inJunk ? 'inbox' : 'junk'} words={inJunk ? 'Not junk' : 'Junk'} disabled={stale || busy} onClick={() => void change({ junk: !inJunk })} />
          <Act more danger icon="trash" words="Delete" disabled={stale || busy} onClick={() => void change({ trash: true })} />
        </div>
      )}
      <div class="ui-modal__body reader">
        {message.state === 'error' && <Notice tone="error">{message.error}</Notice>}
        {m && (
          <>
            {error && <Notice tone="error">{error}</Notice>}
            {m.invitation && <InvitationCard key={m.id} box={box.id} messageId={m.id} />}
            <dl class="reader__head">
              <div><dt>From</dt><dd><Addresses box={box} list={m.from} known={known} onAdded={addedContact} /></dd></div>
              <div><dt>To</dt><dd><Addresses box={box} list={m.to} known={known} onAdded={addedContact} /></dd></div>
              {m.cc.length > 0 && <div><dt>Cc</dt><dd><Addresses box={box} list={m.cc} known={known} onAdded={addedContact} /></dd></div>}
              <div><dt>Date</dt><dd>{new Date(m.received_at).toLocaleString()}</dd></div>
              {box.labels.length > 0 && (
                <div><dt>Labels</dt><dd class="reader__labels">
                  {box.labels.filter((l) => m.labels.includes(l.id)).map((l) => (
                    <span key={l.id} class={`label-chip label--${l.colour}`}>
                      {l.name}
                      <button type="button" class="label-chip__off" aria-label={`Take off ${l.name}`} disabled={busy}
                              onClick={() => void relabel({ remove_labels: [l.id] })}>×</button>
                    </span>
                  ))}
                  {box.labels.some((l) => !m.labels.includes(l.id)) && (
                    <select class="reader__add-label" value="" aria-label="Add a label" disabled={busy}
                            onChange={(e) => { const to = e.currentTarget.value; if (to) void relabel({ add_labels: [to] }); }}>
                      <option value="">+ Label</option>
                      {box.labels.filter((l) => !m.labels.includes(l.id)).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                    </select>
                  )}
                </dd></div>
              )}
            </dl>
            {(m.remote_held || (plain?.remoteHeld && !remote)) && (
              <Notice action={<Button onClick={() => setRemote(true)}>Show pictures</Button>}>
                Pictures from other websites are hidden. They can tell the sender you opened this.
              </Notice>
            )}
            {inJunk && <Notice tone="warning">This was put in Junk. If it's from someone you know, press Not junk.</Notice>}
            {m.encrypted && !plain ? (
              <div class="reader__sealed">
                <p><Ic name="lock" /> Encrypted, so only you can read it.</p>
                {sealedError && <Notice tone="error">{sealedError === 'locked' ? 'Unlock it with your mail passphrase to read it.' : sealedError}</Notice>}
                {(sealedError || opened?.id === m.id) && <Button variant="primary" onClick={() => setTries((n) => n + 1)}>Unlock to read</Button>}
              </div>
            ) : (
              /* The frame's own background is the message page's, so nothing flashes while it draws. */
              <iframe class="reader__body" title="Message" sandbox="allow-popups allow-popups-to-escape-sandbox"
                      style={{ background: colours.surface, colorScheme: colours.dark ? 'dark' : 'light' }}
                      srcdoc={frame(plain ? plain.html : m.html, colours)} />
            )}
            {plain && plain.attachments.length > 0 && (
              <ul class="attachments">
                {plain.attachments.map((a) => (
                  <li key={a.url}><a href={a.url} download={a.name}><Ic name="attach" /> {a.name}</a> <span class="muted">{sizeText(a.size)}</span></li>
                ))}
              </ul>
            )}
            {m.attachments.filter((a) => !a.inline).length > 0 && (
              <ul class="attachments">
                {m.attachments.filter((a) => !a.inline).map((a) => (
                  <li key={a.url}><a href={a.url} download={a.name}><Ic name="attach" /> {a.name}</a> <span class="muted">{sizeText(a.size)}</span>{' '}
                    <button type="button" class="link-button" onClick={() => setSaving(a)}>Save to Files</button></li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </MailWindow>
    {headers && <Headers box={box.id} id={headers} onClose={() => setHeaders(null)} />}
    {saving && <SaveToFiles box={box.id} attachment={saving} onClose={() => setSaving(null)} />}
    </>
  );
}

/** The message's HTML in a page of its own: the frame allows no scripts at all (sandbox). */
/** One of an open message's buttons: an icon and its words, either of which can be hidden by its size. */
function Act({ icon, words, short, main, more, danger, filled, disabled, onClick }: {
  icon: IconName; words: string; short?: string; main?: boolean; more?: boolean; danger?: boolean; filled?: boolean; disabled: boolean; onClick: () => void;
}) {
  return (
    <button type="button" class={`btn act${main ? ' btn--primary' : ''}${more ? ' act--more' : ''}${danger ? ' btn--danger' : ''}`}
            title={words} aria-label={words} disabled={disabled} onClick={onClick}>
      <Ic name={icon} filled={filled} /><span class="act__words">{words}</span><span class="act__short" aria-hidden="true">{short ?? words}</span>
    </button>
  );
}

/** Everything a message's headers say, as they arrived: for finding out where it really came from. */
function Headers({ box, id, onClose }: { box: string; id: string; onClose: () => void }) {
  const [found] = useLoad(() => api<{ headers: string }>(`/mail/${box}/messages/${id}/headers`), [box, id]);
  const [copied, setCopied] = useState(false);
  const text = found.state === 'ready' ? found.data.headers : '';
  return (
    <Modal title="Full headers" intro="The route this email took and what each server said about it. Useful when you're not sure who really sent it." onClose={onClose}>
      <div class="ui-modal__body">
        {found.state === 'error' && <Notice tone="error">{found.error}</Notice>}
        {text && <pre class="headers" tabIndex={0}>{text}</pre>}
      </div>
      <div class="ui-modal__foot">
        <Button variant="primary" disabled={!text} onClick={() => void navigator.clipboard.writeText(text).then(() => setCopied(true))}>{copied ? 'Copied' : 'Copy'}</Button>
        <Button onClick={onClose}>Close</Button>
      </div>
    </Modal>
  );
}

function frame(html: string, c: ThemeColours): string {
  const scheme = c.dark ? 'dark' : 'light';
  // Studio Apps' own emails (Inbox's Email designs) take the theme's colours, as if part of the app:
  // incoming email's <style> is taken out (sanitize.py), so their light and dark are switched here.
  // One its sender always sends dark stays dark in a light theme.
  const own = c.dark ? '.sa-page' : '.sa-page:not(.sa-always-dark)';
  return `<!doctype html><html><head><meta charset="utf-8"><base target="_blank">
<meta name="color-scheme" content="${scheme}">
<style>:root{color-scheme:${scheme}}body{font:15px/1.5 system-ui,sans-serif;margin:12px;color:${c.text};background:${c.surface};word-wrap:break-word}
img{max-width:100%;height:auto}a{color:${c.link}}blockquote{border-left:3px solid ${c.border};margin:0 0 0 4px;padding-left:10px;color:${c.muted}}
.ib-no-picture{color:${c.muted};font-style:italic}
body:has(> ${own}){margin:0;background:${c.bg}}
${own}{background:${c.bg}!important}
${own} .sa-card{background:${c.surface}!important;border-left-color:${c.border}!important;border-right-color:${c.border}!important;border-bottom-color:${c.border}!important}
${own} :is(.sa-body,.sa-text,.sa-text strong){color:${c.text}!important}${own} .sa-text a{color:${c.link}!important}
${own} :is(.sa-foot,.sa-foot a){color:${c.muted}!important;border-color:${c.border}!important}
${c.dark ? '.sa-light{display:none!important}.sa-dark{display:block!important;max-height:none!important;overflow:visible!important}' : ''}</style>
</head><body>${html}</body></html>`;
}

/** The folders a folder may go inside: any but itself and the folders inside it. */
function placesFor(box: MyBox, folder?: Folder): Array<[string, string]> {
  const below = new Set<string>(folder ? [folder.id] : []);
  for (const f of box.folders) if (f.parent_id && below.has(f.parent_id)) below.add(f.id);
  return [['', 'Nothing: at the top'], ...box.folders.filter((f) => !below.has(f.id)).map((f): [string, string] => [f.id, f.label])];
}

function FolderBox({ box, folder, onClose }: { box: MyBox; folder?: Folder; onClose: (changed: boolean) => void }) {
  const [name, setName] = useState(folder?.name ?? '');
  const [parent, setParent] = useState(folder?.parent_id ?? '');
  const [busy, error, run] = useAction();
  const hasFolders = Boolean(folder && box.folders.some((f) => f.parent_id === folder.id));
  return (
    <Modal title={folder ? `Folder: ${folder.name}` : 'New folder'} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          const body = { name, parent_id: parent || null };
          if (folder) await api(`/mail/${box.id}/folders/${folder.id}`, 'PATCH', body);
          else await api(`/mail/${box.id}/folders`, 'POST', body);
          onClose(true);
        });
      }}>
        <div class="ui-modal__body">
          <Field label="Name" value={name} onValue={setName} required />
          <Select label="Inside" value={parent} onValue={setParent} options={placesFor(box, folder)}
                  hint="Put it inside another folder, such as Inbox, or keep it at the top." />
          {folder && <p class="hint">{hasFolders ? 'A folder can be deleted once it\'s empty and has no folders inside it.' : 'A folder can be deleted once it\'s empty.'}</p>}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>{folder ? 'Save' : 'Make folder'}</Button>
          {folder && <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api(`/mail/${box.id}/folders/${folder.id}`, 'DELETE'); onClose(true); })}>Delete folder</Button>}
        </div>
      </form>
    </Modal>
  );
}

function LabelBox({ box, label, onClose }: { box: MyBox; label?: Label; onClose: (changed: boolean, gone?: string) => void }) {
  const [name, setName] = useState(label?.name ?? '');
  const [colour, setColour] = useState<LabelColour>(label?.colour ?? 'blue');
  const [busy, error, run] = useAction();
  return (
    <Modal title={label ? `Label: ${label.name}` : 'New label'} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          if (label) await api(`/mail/${box.id}/labels/${label.id}`, 'PATCH', { name, colour });
          else await api(`/mail/${box.id}/labels`, 'POST', { name, colour });
          onClose(true);
        });
      }}>
        <div class="ui-modal__body">
          <Field label="Name" value={name} onValue={setName} required placeholder="e.g. Clients" />
          <fieldset class="label-colours">
            <legend>Colour</legend>
            {LABEL_COLOURS.map((c) => (
              <label key={c} class={`label-colour label--${c}${colour === c ? ' is-on' : ''}`} title={c}>
                <input type="radio" name="label-colour" value={c} checked={colour === c} onChange={() => setColour(c)} aria-label={c} />
              </label>
            ))}
          </fieldset>
          <p class="hint">A message can have as many labels as you like, and keeps them when it's moved to another folder.
            {label && ' Deleting a label takes it off every message; the messages stay where they are.'}</p>
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>{label ? 'Save' : 'Make label'}</Button>
          {label && <Button variant="danger" busy={busy} onClick={() => {
            if (confirm(`Delete the label ${label.name}? It's taken off every message; the messages stay.`)) {
              void run(async () => { await api(`/mail/${box.id}/labels/${label.id}`, 'DELETE'); onClose(true, label.id); });
            }
          }}>Delete label</Button>}
        </div>
      </form>
    </Modal>
  );
}

/** A message's addresses, each with "+ Contact" when it isn't one of the mailbox's contacts yet:
 * one press adds it, with the name the message gave. */
function Addresses({ box, list, known, onAdded }: {
  box: MyBox; list: EmailAddress[]; known: Set<string> | null; onAdded: (email: string) => void;
}) {
  const [adding, setAdding] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const add = (a: EmailAddress) => {
    setAdding(a.email);
    setProblem(null);
    api(`/contacts/${box.id}`, 'POST', { name: a.name ?? '', email: a.email })
      .then(() => onAdded(a.email))
      .catch((e: unknown) => {
        // Already there (added elsewhere meanwhile) counts as added.
        if (e && typeof e === 'object' && (e as { status?: number }).status === 409) onAdded(a.email);
        else setProblem(describe(e));
      })
      .finally(() => setAdding(null));
  };
  return (
    <>
      {list.map((a) => (
        <span key={a.email} class="address">
          {a.name ? <>{a.name} <span class="muted">&lt;{a.email}&gt;</span></> : a.email}
          {known && !known.has(a.email.toLowerCase()) && (
            <button type="button" class="link-button address__add" disabled={adding === a.email}
                    title={`Add ${a.email} to ${box.shared ? `${box.name || box.address}'s` : 'your'} contacts`}
                    onClick={() => add(a)}>{adding === a.email ? 'Adding…' : '+ Contact'}</button>
          )}
        </span>
      ))}
      {problem && <span class="danger small"> {problem}</span>}
    </>
  );
}
