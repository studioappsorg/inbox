/**
 * Mail: folders on the left, one page of messages in the middle, the message in a pop-up over
 * the list (so you never scroll back to find your place), and writing in a pop-up too.
 */

import { Badge, Button, EmptyState, Field, Modal, Notice, ServerPages, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useState } from 'preact/hooks';
import {
  api, apiUrl, sizeText, when, who,
  type Folder, type MessageDetail, type MessagePage, type MyBox, type Summary,
} from '../api';
import { navigate, usePath } from '../router';
import { useSession } from '../session';
import { describe, useAction, useLoad } from '../ui';
import { Compose, type ComposeStart } from './Compose';
import { Screen } from './Shell';

const ROW = 52;

interface Filters { q: string; unread: boolean; flagged: boolean; attachments: boolean }
const NO_FILTERS: Filters = { q: '', unread: false, flagged: false, attachments: false };

export function MailScreen({ box }: { box: string | null }) {
  const path = usePath();
  const { session } = useSession();
  const [boxes, reloadBoxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const [again, setAgain] = useState(0);
  const [composing, setComposing] = useState<ComposeStart | null>(null);
  const [newFolder, setNewFolder] = useState(false);
  const [editFolder, setEditFolder] = useState<Folder | null>(null);
  const refresh = () => {
    reloadBoxes();
    setAgain((n) => n + 1);
  };

  const all = boxes.state === 'ready' ? boxes.data.data : [];
  const current = all.find((b) => b.id === box) ?? all[0] ?? null;
  const folderParam = new URLSearchParams(location.search).get('folder');
  const inbox = current?.folders.find((f) => f.role === 'inbox') ?? current?.folders[0] ?? null;
  const folder = current?.folders.find((f) => f.id === folderParam) ?? (folderParam === 'all' ? null : inbox);

  useLive(current?.id ?? null, refresh);

  const open = (b: MyBox, f: Folder | null) => navigate(`/mail/${b.id}?folder=${f ? f.id : 'all'}`);
  const left: PanelContent = {
    title: 'Folders',
    count: all.reduce((n, b) => n + (b.folders.find((f) => f.role === 'inbox')?.unread ?? 0), 0),
    body: (
      <div class="folders">
        <Button variant="primary" onClick={() => current && setComposing({ box: current.id })} disabled={!current}>✎ New message</Button>
        {all.map((b) => (
          <section key={b.id} class="folders__box">
            {all.length > 1 && <h3 class="side-title" title={b.address}>{b.shared ? `${b.name || b.address} (shared)` : 'Mine'}</h3>}
            <ul>
              {b.folders.map((f) => (
                <li key={f.id}>
                  <a href="#" class={`folder${current?.id === b.id && folder?.id === f.id ? ' is-active' : ''}`}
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
          </section>
        ))}
      </div>
    ),
  };

  if (boxes.state === 'error') {
    return (
      <Screen path={path}>
        {session.user.role === 'owner' && !session.mailbox
          ? <EmptyState title="No mailbox yet" action={<Button variant="primary" onClick={() => navigate('/settings/domain')}>Choose your domain</Button>}>
              <p>Choose your email domain and your mailbox is made straight away.</p>
            </EmptyState>
          : <Notice tone="error">{boxes.error}</Notice>}
      </Screen>
    );
  }
  return (
    <Screen path={path} left={left}>
      {current && (
        <MessageList key={`${current.id}:${folder?.id ?? 'all'}`} box={current} folder={folder} again={again} onChanged={refresh}
                     onCompose={setComposing} />
      )}
      {boxes.state === 'loading' && <p class="muted">Loading…</p>}
      {composing && (
        <Compose start={composing} boxes={all} onClose={(sent) => { setComposing(null); if (sent) refresh(); }} />
      )}
      {newFolder && current && <FolderBox box={current} onClose={(made) => { setNewFolder(false); if (made) refresh(); }} />}
      {editFolder && current && (
        <FolderBox box={current} folder={editFolder} onClose={(changed) => {
          setEditFolder(null);
          if (changed) { refresh(); open(current, inbox); }
        }} />
      )}
    </Screen>
  );
}

function folderIcon(role: string | null): string {
  return ({ inbox: '📥', drafts: '📝', sent: '📤', archive: '🗄', junk: '🚫', trash: '🗑' } as Record<string, string>)[role ?? ''] ?? '📁';
}

/** New mail as it arrives: the mail server's change notices, or every 30 seconds without them. */
function useLive(box: string | null, onChange: () => void) {
  useEffect(() => {
    if (!box) return;
    let timer = 0;
    let source: EventSource | null = null;
    const nudge = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(onChange, 400);
    };
    try {
      source = new EventSource(apiUrl(`/mail/${box}/events`), { withCredentials: true });
      source.addEventListener('state', nudge);
      source.onerror = () => {
        source?.close();
        source = null;
      };
    } catch {
      source = null;
    }
    const poll = window.setInterval(() => !source && onChange(), 30000);
    return () => {
      source?.close();
      window.clearInterval(poll);
      window.clearTimeout(timer);
    };
  }, [box]);
}

function MessageList({ box, folder, again, onChanged, onCompose }: {
  box: MyBox; folder: Folder | null; again: number; onChanged: () => void; onCompose: (start: ComposeStart) => void;
}) {
  const [typed, setTyped] = useState('');
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [shown, setShown] = useState<Summary[]>([]);
  const [opened, setOpened] = useState<string | null>(null);
  const [busy, error, run] = useAction();
  const searching = Boolean(filters.q || filters.unread || filters.flagged || filters.attachments);

  const query = useMemo(() => {
    const q = new URLSearchParams();
    if (folder && !filters.q) q.set('folder', folder.id); // a search looks everywhere
    if (filters.q) q.set('q', filters.q);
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
          <h1>{searching && filters.q ? `Searching for “${filters.q}”` : folder ? folder.name : 'All mail'}</h1>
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
        <label class="check check--inline"><input type="checkbox" checked={filters.unread} onChange={(e) => setFilters({ ...filters, unread: e.currentTarget.checked })} /> Unread</label>
        <label class="check check--inline"><input type="checkbox" checked={filters.flagged} onChange={(e) => setFilters({ ...filters, flagged: e.currentTarget.checked })} /> Starred</label>
        <label class="check check--inline"><input type="checkbox" checked={filters.attachments} onChange={(e) => setFilters({ ...filters, attachments: e.currentTarget.checked })} /> Attachments</label>
        {searching && <button type="button" class="link-button" onClick={() => { setTyped(''); setFilters(NO_FILTERS); }}>Clear</button>}
      </form>
      <div class="mail__bulk" aria-live="polite">
        <label class="check check--inline">
          <input type="checkbox" checked={all} aria-label="Select all on this page"
                 onChange={() => setSelected(all ? new Set() : new Set(shown.map((m) => m.id)))} />
          {selected.size ? `${selected.size} selected` : 'Select'}
        </label>
        {selected.size > 0 && (
          <>
            <Button busy={busy} onClick={() => void act({ seen: true })}>Mark read</Button>
            <Button busy={busy} onClick={() => void act({ seen: false })}>Mark unread</Button>
            <Button busy={busy} onClick={() => void act({ flagged: true })}>★ Star</Button>
            <select class="mail__move" value="" aria-label="Move to" onChange={(e) => { const to = e.currentTarget.value; if (to) void act({ move_to: to }); }}>
              <option value="">Move to…</option>
              {moveTargets.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            </select>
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
          const got = await api<MessagePage>(`/mail/${box.id}/messages?${query}&limit=${Math.min(limit, 100)}&offset=${offset}`);
          setShown(got.data);
          return got;
        }}
        problem={describe}
        empty={<EmptyState title={searching ? 'Nothing found' : 'Nothing here'}>{searching ? <p>Try other words, or clear the search.</p> : <p>New mail appears here as it arrives.</p>}</EmptyState>}
      >
        {(messages) => (
          <ul class="messages" role="list">
            {messages.map((m) => (
              <li key={m.id} class={`message-row${m.seen ? '' : ' is-unread'}${selected.has(m.id) ? ' is-selected' : ''}`}>
                <input type="checkbox" checked={selected.has(m.id)} onChange={() => toggle(m.id)} aria-label={`Select ${m.subject || 'message'}`} />
                <button type="button" class={`star${m.flagged ? ' is-on' : ''}`} aria-label={m.flagged ? 'Remove star' : 'Star'}
                        onClick={() => void run(async () => { await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [m.id], flagged: !m.flagged }); onChanged(); })}>
                  {m.flagged ? '★' : '☆'}
                </button>
                <button type="button" class="message-row__open" onClick={() => {
                  if (m.draft) onCompose({ box: box.id, draft: m.id });
                  else setOpened(m.id);
                }}>
                  <span class="message-row__who">{folder?.role === 'sent' || folder?.role === 'drafts' ? `To: ${who(m.to) || '(nobody yet)'}` : who(m.from) || '(unknown)'}</span>
                  <span class="message-row__text">
                    <span class="message-row__subject">{m.subject || '(no subject)'}</span>
                    <span class="message-row__preview"> {m.preview}</span>
                  </span>
                  <span class="message-row__meta">
                    {m.draft && <Badge tone="warning">Draft</Badge>}
                    {m.answered && <span title="Replied" aria-label="Replied">↩</span>}
                    {m.attachments && <span title="Has attachments" aria-label="Has attachments">📎</span>}
                    <time dateTime={m.received_at}>{when(m.received_at)}</time>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </ServerPages>
      {opened && (
        <Reader box={box} id={opened} order={shown.map((m) => m.id)} onOpen={setOpened}
                onClose={() => { setOpened(null); onChanged(); }} onCompose={(start) => { setOpened(null); onCompose(start); }} />
      )}
    </div>
  );
}

function Reader({ box, id, order, onOpen, onClose, onCompose }: {
  box: MyBox; id: string; order: string[]; onOpen: (id: string) => void; onClose: () => void; onCompose: (start: ComposeStart) => void;
}) {
  const [remote, setRemote] = useState(false);
  const [message] = useLoad(() => api<MessageDetail>(`/mail/${box.id}/messages/${id}${remote ? '?remote=1' : ''}`), [id, remote]);
  const [busy, error, run] = useAction();
  const at = order.indexOf(id);
  const junkFolder = box.folders.find((f) => f.role === 'junk');
  const change = (body: Record<string, unknown>, close = true) =>
    run(async () => {
      await api(`/mail/${box.id}/messages/change`, 'POST', { ids: [id], ...body });
      if (close) onClose();
    });
  const m = message.state === 'ready' ? message.data : null;
  const inJunk = Boolean(m && junkFolder && m.folders.includes(junkFolder.id));
  return (
    <Modal title={m ? m.subject || '(no subject)' : 'Loading…'} onClose={onClose}>
      <div class="ui-modal__body reader">
        {message.state === 'error' && <Notice tone="error">{message.error}</Notice>}
        {m && (
          <>
            <div class="reader__actions">
              <Button variant="primary" onClick={() => onCompose({ box: box.id, reply: m, mode: 'reply' })}>↩ Reply</Button>
              {m.to.length + m.cc.length > 1 && <Button onClick={() => onCompose({ box: box.id, reply: m, mode: 'all' })}>Reply all</Button>}
              <Button onClick={() => onCompose({ box: box.id, reply: m, mode: 'forward' })}>Forward ➜</Button>
              <Button busy={busy} onClick={() => void change({ flagged: !m.flagged }, false)}>{m.flagged ? '★ Starred' : '☆ Star'}</Button>
              <Button busy={busy} onClick={() => void change({ seen: false })}>Mark unread</Button>
              <Button busy={busy} onClick={() => void change({ junk: !inJunk })}>{inJunk ? 'Not junk' : 'Junk'}</Button>
              <Button variant="danger" busy={busy} onClick={() => void change({ trash: true })}>Delete</Button>
              <span class="reader__nav">
                <button type="button" class="btn" disabled={at <= 0} onClick={() => onOpen(order[at - 1]!)} aria-label="Newer">‹</button>
                <button type="button" class="btn" disabled={at < 0 || at >= order.length - 1} onClick={() => onOpen(order[at + 1]!)} aria-label="Older">›</button>
              </span>
            </div>
            {error && <Notice tone="error">{error}</Notice>}
            <dl class="reader__head">
              <div><dt>From</dt><dd>{m.from.map((a) => <span key={a.email} class="address">{a.name ? <>{a.name} <span class="muted">&lt;{a.email}&gt;</span></> : a.email}</span>)}</dd></div>
              <div><dt>To</dt><dd>{who(m.to)}</dd></div>
              {m.cc.length > 0 && <div><dt>Cc</dt><dd>{who(m.cc)}</dd></div>}
              <div><dt>Date</dt><dd>{new Date(m.received_at).toLocaleString()}</dd></div>
            </dl>
            {m.remote_held && (
              <Notice action={<Button onClick={() => setRemote(true)}>Show pictures</Button>}>
                Pictures from other websites are hidden. They can tell the sender you opened this.
              </Notice>
            )}
            {inJunk && <Notice tone="warning">This was put in Junk. If it's from someone you know, press Not junk.</Notice>}
            <iframe class="reader__body" title="Message" sandbox="allow-popups allow-popups-to-escape-sandbox"
                    srcdoc={frame(m.html)} />
            {m.attachments.filter((a) => !a.inline).length > 0 && (
              <ul class="attachments">
                {m.attachments.filter((a) => !a.inline).map((a) => (
                  <li key={a.url}><a href={a.url} download={a.name}>📎 {a.name}</a> <span class="muted">{sizeText(a.size)}</span></li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}

/** The message's HTML in a page of its own: the frame allows no scripts at all (sandbox). */
function frame(html: string): string {
  const dark = document.documentElement.dataset.theme === 'dark';
  return `<!doctype html><html><head><meta charset="utf-8"><base target="_blank">
<style>body{font:15px/1.5 system-ui,sans-serif;margin:12px;color:${dark ? '#e8ecf3' : '#1d2433'};background:${dark ? '#151c2c' : '#fff'};word-wrap:break-word}
img{max-width:100%;height:auto}a{color:${dark ? '#8ab4f8' : '#2f5d8a'}}blockquote{border-left:3px solid #9aa;margin:0 0 0 4px;padding-left:10px;color:#667}</style>
</head><body>${html}</body></html>`;
}

function FolderBox({ box, folder, onClose }: { box: MyBox; folder?: Folder; onClose: (changed: boolean) => void }) {
  const [name, setName] = useState(folder?.name ?? '');
  const [busy, error, run] = useAction();
  return (
    <Modal title={folder ? `Folder: ${folder.name}` : 'New folder'} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          if (folder) await api(`/mail/${box.id}/folders/${folder.id}`, 'PATCH', { name });
          else await api(`/mail/${box.id}/folders`, 'POST', { name });
          onClose(true);
        });
      }}>
        <div class="ui-modal__body">
          <Field label="Name" value={name} onValue={setName} required />
          {folder && <p class="hint">A folder can be deleted once it's empty.</p>}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>{folder ? 'Rename' : 'Make folder'}</Button>
          {folder && <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api(`/mail/${box.id}/folders/${folder.id}`, 'DELETE'); onClose(true); })}>Delete folder</Button>}
        </div>
      </form>
    </Modal>
  );
}
