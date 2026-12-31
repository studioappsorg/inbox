/**
 * Notes, like Apple Notes (design: docs/Notes-and-Passwords-Design.md §1). On the left, the
 * folders: Notes, the folders inside it, and Recently deleted. In the middle, the notes in the
 * open folder, pinned ones first, then newest edit first, with a search over every note. On the
 * right, the open note: its first line is its title, it saves as you type, and it has headings,
 * lists, checklists and quotes.
 *
 * The notes are kept in the mailbox's Notes folder, so they show in Apple Notes on an iPhone or
 * Mac set up with the same account too.
 *
 * Pictures sit in the text; files can be attached below it. A team's shared mailbox has notes
 * too, listed under its name on the left. Drag a note onto a folder to move it there.
 *
 * The address says where: /notes (your own, all notes), /notes/<mailbox>/<all | folder | deleted>.
 */

import { useBackCloses, usePhone } from '../phone';
import { Ic } from '../icons';
import { Button, EmptyState, Modal, Notice, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { api, apiUrl, sizeText, upload, type MyBox, type Uploaded } from '../api';
import { pictureData } from '../editor';
import { navigate } from '../router';
import { describe, passing, useAction, useLoad } from '../ui';
import { openSealed, pgp, requestUnlock } from '../crypto/unlock';
import { reach } from '../reach';
import { Screen, rememberPlace } from './Shell';

export interface NoteFolder { id: string; name: string; depth: number; parent: string | null; count: number }
export interface NoteSummary {
  id: string; uuid: string; title: string; preview: string; updated: string | null;
  pinned: boolean; folder: string | null; deleted: boolean; encrypted: boolean; locked: boolean;
}
interface Attached { blob_id: string; name: string; type: string; size: number; url?: string }
interface Note extends NoteSummary { html: string; encrypted_url: string | null; attachments: Attached[] }

/** The note being written: what the editor holds, and what's been saved of it. */
interface Open {
  /** The copy on the server it replaces when saved (none for a new note not yet saved). */
  id: string | null;
  uuid: string;
  folder: string | null;
  pinned: boolean;
  html: string;
  deleted: boolean;
  attachments: Attached[];
  /** Locked with the mail passphrase: saved encrypted, as locked-note.asc. */
  locked: boolean;
}

export const notesHref = (box: string, where = 'all') => `/notes/${encodeURIComponent(box)}/${encodeURIComponent(where)}`;
const NOTE_DRAG = 'application/x-inbox-note';

const newUuid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`).toUpperCase();

function shortWhen(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
  if (now.getTime() - d.getTime() < 6 * 86_400_000) return d.toLocaleDateString(undefined, { weekday: 'long' });
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' });
}

export function NotesScreen({ path }: { path: string }) {
  const [boxes] = useLoad(() => api<{ data: MyBox[] }>('/mail'), []);
  const mine = boxes.state === 'ready' ? boxes.data.data : [];
  const plain = path.split('?')[0]!;
  const [boxPart, wherePart] = plain.split('/').slice(2).map((x) => decodeURIComponent(x));
  const box = mine.find((b) => b.id === boxPart) ?? mine[0] ?? null;
  const where = (box && boxPart === box.id ? wherePart : '') || 'all';
  const [again, setAgain] = useState(0);
  const [folders, reloadFolders] = useLoad(
    () => (box ? api<{ data: NoteFolder[] }>(`/notes/${box.id}/folders`) : Promise.resolve({ data: [] as NoteFolder[] })),
    [box?.id, again],
  );
  const all = folders.state === 'ready' ? folders.data.data : [];
  const deleted = where === 'deleted';
  const folder = deleted ? null : all.find((f) => f.id === where) ?? null;
  useEffect(() => rememberPlace('notes', plain), [plain]);

  const [making, setMaking] = useState(false);
  const [editing, setEditing] = useState<{ box: MyBox; folder: NoteFolder } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const refresh = () => { setAgain((n) => n + 1); reloadFolders(); };
  const dropped = (target: MyBox, to: string, e: DragEvent) => {
    const raw = e.dataTransfer?.getData(NOTE_DRAG);
    if (!raw) return;
    e.preventDefault();
    const { box: from, id } = JSON.parse(raw) as { box: string; id: string };
    if (from !== target.id) { setProblem('A note moves between folders of the same mailbox.'); return; }
    setProblem(null);
    void api(`/notes/${target.id}/move`, 'POST', { ids: [id], folder: to }).then(refresh).catch((err) => setProblem(describe(err)));
  };

  const left: PanelContent = {
    title: 'Notes',
    body: (
      <div class="folders notes-side">
        {problem && <Notice tone="error">{problem}</Notice>}
        {mine.map((b) => (
          <BoxFolders key={b.id} box={b} titled={mine.length > 1} current={box?.id === b.id ? where : null} again={again}
                      onEdit={(f) => setEditing({ box: b, folder: f })} onDrop={(to, e) => dropped(b, to, e)} />
        ))}
        <button type="button" class="link-button" disabled={!box} onClick={() => setMaking(true)}>+ New folder</button>
      </div>
    ),
  };

  if (boxes.state === 'error') return <Screen path={path} left={left}><Notice tone="error">{boxes.error}</Notice></Screen>;
  return (
    <Screen path={path} left={left}>
      {box && folders.state === 'ready' && (
        <NotesPane key={`${box.id}:${where}`} box={box} folder={folder} root={all[0] ?? null} folders={all} deleted={deleted}
                   again={again} onChanged={refresh} />
      )}
      {(boxes.state === 'loading' || folders.state === 'loading') && <p class="muted">Loading…</p>}
      {folders.state === 'error' && <Notice tone="error">{folders.error}</Notice>}
      {making && box && (
        <FolderBox title="New folder" initial="" onClose={() => setMaking(false)}
                   save={async (name) => {
                     const r = await api<{ id: string }>(`/notes/${box.id}/folders`, 'POST', { name, parent: folder?.id ?? null });
                     refresh();
                     navigate(notesHref(box.id, r.id));
                   }} />
      )}
      {editing && (
        <FolderBox title={`Folder: ${editing.folder.name}`} initial={editing.folder.name} onClose={() => setEditing(null)}
                   save={async (name) => { await api(`/notes/${editing.box.id}/folders/${editing.folder.id}`, 'PATCH', { name }); refresh(); }}
                   remove={async () => {
                     await api(`/notes/${editing.box.id}/folders/${editing.folder.id}`, 'DELETE');
                     refresh();
                     navigate(notesHref(editing.box.id));
                   }} />
      )}
    </Screen>
  );
}

/** One mailbox's notes folders, in the panel on the left. */
function BoxFolders({ box, titled, current, again, onEdit, onDrop }: {
  box: MyBox; titled: boolean; current: string | null; again: number;
  onEdit: (f: NoteFolder) => void; onDrop: (to: string, e: DragEvent) => void;
}) {
  const [folders] = useLoad(() => api<{ data: NoteFolder[] }>(`/notes/${box.id}/folders`), [box.id, again]);
  const all = folders.state === 'ready' ? folders.data.data : [];
  const [over, setOver] = useState<string | null>(null);
  const target = (id: string) => ({
    onDragOver: (e: DragEvent) => { if (e.dataTransfer?.types.includes(NOTE_DRAG)) { e.preventDefault(); setOver(id); } },
    onDragLeave: () => setOver((o) => (o === id ? null : o)),
    onDrop: (e: DragEvent) => { setOver(null); onDrop(id, e); },
  });
  const link = (where: string, label: preact.ComponentChildren, extra?: preact.ComponentChildren) => (
    <a href="#" class={`folder${current === where ? ' is-active' : ''}${over === where ? ' is-drop-target' : ''}`}
       onClick={(e) => { e.preventDefault(); navigate(notesHref(box.id, where)); }}>
      <span class="folder__name">{label}</span>{extra}
    </a>
  );
  return (
    <section class="folders__box">
      {titled && <h3 class="side-title" title={box.address}>{box.shared ? `${box.name || box.address} (team)` : 'Mine'}</h3>}
      {folders.state === 'error' && <p class="muted small">{folders.error}</p>}
      <ul class="notes-folders">
        <li>{link('all', <><Ic name="note" /> All notes</>)}</li>
        {all.map((f) => (
          <li key={f.id} style={f.depth ? { paddingLeft: `${Math.min(f.depth, 6) * 14}px` } : undefined} {...target(f.id)}>
            {link(f.id, <><Ic name="folder" /> {f.name}</>, f.count > 0 ? <span class="folder__count folder__count--quiet">{f.count}</span> : undefined)}
            {f.depth > 0 && <button type="button" class="folder__edit" aria-label={`Rename or delete ${f.name}`} onClick={() => onEdit(f)}>⋯</button>}
          </li>
        ))}
        <li>{link('deleted', <><Ic name="trash" /> Recently deleted</>)}</li>
      </ul>
    </section>
  );
}

/** What's being saved for each mailbox. Kept outside the screen, so an edit that couldn't be saved yet goes
 * on being tried after going to Mail, say, and is there to finish before the note opens again. */
interface Saver { timer: number | null; pending: Open | null; running: Promise<void> | null }
const savers = new Map<string, Saver>();
function saverOf(box: string): Saver {
  let found = savers.get(box);
  if (!found) savers.set(box, (found = { timer: null, pending: null, running: null }));
  return found;
}
window.addEventListener('beforeunload', (e) => {
  if ([...savers.values()].some((s) => s.pending || s.running)) e.preventDefault();
});
const TRY_AGAIN_MS = 5000;

function NotesPane({ box, folder, root, folders, deleted, again, onChanged }: {
  box: MyBox; folder: NoteFolder | null; root: NoteFolder | null; folders: NoteFolder[]; deleted: boolean; again: number;
  onChanged: () => void;
}) {
  const [typed, setTyped] = useState('');
  const [words, setWords] = useState('');
  const [list, setList] = useState<NoteSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [open, setOpen] = useState<Open | null>(null);
  const [loading, setLoading] = useState(false);
  const [locked, setLocked] = useState<NoteSummary | null>(null);
  const [busy, error, run, setError] = useAction();
  const reloadList = () => {
    const q = new URLSearchParams();
    if (folder) q.set('folder', folder.id);
    if (deleted) q.set('deleted', '1');
    if (words) q.set('q', words);
    return api<{ data: NoteSummary[] }>(`/notes/${box.id}?${q}`)
      .then((r) => { setList(r.data); setListError(null); return r.data; })
      .catch((e) => { setListError(describe(e)); return [] as NoteSummary[]; });
  };
  useEffect(() => { void reloadList(); }, [folder?.id, deleted, words, again]);

  // ---- saving as you type
  const saver = useRef(saverOf(box.id));
  saver.current = saverOf(box.id);
  /** Why the last changes aren't saved, while they aren't. */
  const [unsaved, setUnsaved] = useState<string | null>(null);
  const openRef = useRef<Open | null>(null);
  openRef.current = open;

  /** Save what's been typed. False: it couldn't be, so it's kept, and tried again if that may help. */
  const flush = async (): Promise<boolean> => {
    const s = saver.current;
    if (s.timer) { clearTimeout(s.timer); s.timer = null; }
    while (s.running) await s.running;
    const note = s.pending;
    s.pending = null;
    if (!note) return true;
    let done = true;
    s.running = (async () => {
      try {
        const empty = !textOf(note.html).trim() && !note.html.includes('<img') && !note.attachments.length;
        if (empty && !note.id) return; // a new note with nothing in it isn't kept
        const body = note.locked
          ? await lockedBody(box.id, note)
          : { html: await keepable(note.html), attachments: await uploaded(box.id, note.attachments) };
        const saved = await api<NoteSummary>(`/notes/${box.id}`, 'PUT', {
          ...body, uuid: note.uuid, folder: note.folder, pinned: note.pinned, replaces: note.id, locked: note.locked,
        });
        if (openRef.current?.uuid === note.uuid) setOpen((o) => (o && o.uuid === note.uuid ? { ...o, id: saved.id } : o));
        // Later changes made while this one was saving replace this copy.
        if (s.pending && s.pending.uuid === note.uuid) s.pending = { ...s.pending, id: saved.id };
        setList((l) => {
          const rest = (l ?? []).filter((n) => n.uuid !== saved.uuid);
          return deleted ? rest : sortNotes([saved, ...rest]);
        });
        onChangedQuietly();
        setUnsaved(null);
      } catch (e) {
        done = false;
        s.pending ??= note; // unless something newer has been typed since
        setUnsaved(passing(e) ? "They're kept here, and saved as soon as Inbox can be reached." : `${describe(e)} They're kept here while this page is open.`);
        if (passing(e) && !s.timer) s.timer = window.setTimeout(() => { s.timer = null; void flush(); }, TRY_AGAIN_MS);
      } finally {
        s.running = null;
      }
    })();
    await s.running;
    return done;
  };
  /** Before showing something else in the note's place. False: stay with it. */
  const settled = async (): Promise<boolean> => {
    if (await flush()) return true;
    if (!confirm("Your last changes to this note aren't saved yet. Leave it and lose them?")) return false;
    drop();
    return true;
  };
  const drop = () => {
    const s = saver.current;
    if (s.timer) { clearTimeout(s.timer); s.timer = null; }
    s.pending = null;
    setUnsaved(null);
  };
  useEffect(() => {
    // Left unsaved when this screen was last open: finished first, so the list is right.
    if (saver.current.pending || saver.current.running) void flush().then((ok) => { if (ok) void reloadList(); });
    const online = () => { if (saver.current.pending) void flush(); };
    window.addEventListener('online', online);
    return () => window.removeEventListener('online', online);
  }, []);
  const changedFolders = useRef(false);
  const onChangedQuietly = () => { changedFolders.current = true; };
  useEffect(() => () => { void flush().then(() => changedFolders.current && onChanged()); }, []);

  const typedNow = (html: string, attachments?: Attached[]) => {
    const current = openRef.current;
    if (!current) return;
    const next = { ...current, html, attachments: attachments ?? current.attachments };
    setOpen(next);
    const s = saver.current;
    s.pending = { ...next, id: s.pending?.uuid === next.uuid ? s.pending.id : next.id };
    if (s.timer) clearTimeout(s.timer);
    s.timer = window.setTimeout(() => void flush(), 700);
  };

  const choose = async (n: NoteSummary) => {
    if (!(await settled())) return;
    setLoading(true);
    setError(null);
    try {
      const got = await api<Note>(`/notes/${box.id}/${n.id}`);
      let html = got.html;
      let attachments: Attached[] = got.attachments ?? [];
      setLocked(null);
      if (got.encrypted_url) {
        // Only I can read my mail is on: the note is encrypted too, and opens here, in the browser.
        const opened = await openSealed(got.encrypted_url, true);
        if (!opened) { setOpen(null); setLocked(n); return; }
        html = opened.html;
        attachments = opened.attachments.map((a) => ({ blob_id: '', ...a }));
      }
      if (got.locked) {
        // A locked note: its words are in locked-note.asc, which only this browser opens.
        const sealed = attachments.find((a) => a.name === LOCKED_FILE);
        if (!sealed?.url) throw new Error('This locked note is missing its locked part.');
        if (!(await requestUnlock())) { setOpen(null); setLocked(n); return; }
        const own = new URL(sealed.url, location.href);
        const armored = await (await reach(own.protocol === 'blob:' ? sealed.url : own.pathname + own.search, { credentials: 'same-origin' })).text();
        const opened = await (await pgp()).open(armored, true);
        setOpen({ id: got.id, uuid: got.uuid, folder: got.folder, pinned: got.pinned, html: opened.html, deleted: got.deleted,
                  attachments: opened.attachments.map((x) => ({ blob_id: '', ...x })), locked: true });
        return;
      }
      setOpen({ id: got.id, uuid: got.uuid, folder: got.folder, pinned: got.pinned, html, deleted: got.deleted, attachments, locked: false });
    } catch (e) {
      setError(describe(e));
      void reloadList();
    } finally {
      setLoading(false);
    }
  };
  const phone = usePhone();
  const fresh = async () => {
    if (!(await settled())) return;
    setOpen({ id: null, uuid: newUuid(), folder: folder?.id ?? root?.id ?? null, pinned: false, html: '', deleted: false, attachments: [], locked: false });
  };
  const shut = () => void settled().then((ok) => { if (ok) setOpen(null); });
  useBackCloses(phone && open !== null, shut);
  const [needKey, setNeedKey] = useState(false);
  const toggleLock = () =>
    run(async () => {
      const current = openRef.current;
      if (!current) return;
      if (!current.locked) {
        const status = await api<{ has_key: boolean }>('/me/privacy');
        if (!status.has_key) { setNeedKey(true); return; }
      } else if (!(await requestUnlock())) {
        return;
      }
      const next = { ...current, locked: !current.locked };
      setOpen(next);
      const s = saver.current;
      s.pending = { ...next, id: s.pending?.uuid === next.uuid ? s.pending.id : next.id };
      await flush();
      await reloadList();
    });
  const attach = (list: FileList | null) =>
    run(async () => {
      const current = openRef.current;
      if (!list || !current) return;
      const added: Attached[] = [];
      for (const file of Array.from(list)) {
        if (file.size > 25 * 1024 * 1024) throw new Error(`${file.name} is bigger than 25 MB`);
        added.push(await upload<Uploaded>(`/mail/${box.id}/attachments`, file));
      }
      typedNow(current.html, [...current.attachments, ...added]);
    });
  const remove = () =>
    run(async () => {
      if (!open) return;
      await flush();
      const id = saver.current.pending?.id ?? open.id;
      if (id) await api(`/notes/${box.id}/delete`, 'POST', { ids: [id] });
      drop(); // so a save still waiting can't bring it back
      setOpen(null);
      await reloadList();
      onChanged();
    });
  const restore = () =>
    run(async () => {
      if (!open?.id) return;
      await api(`/notes/${box.id}/restore`, 'POST', { ids: [open.id] });
      setOpen(null);
      await reloadList();
      onChanged();
    });
  const pin = () =>
    run(async () => {
      if (!open) return;
      if (!(await flush())) return;
      const id = openRef.current?.id;
      if (!id) return;
      await api(`/notes/${box.id}/${id}/pin`, 'POST', { pinned: !open.pinned });
      setOpen((o) => (o ? { ...o, pinned: !o.pinned } : o));
      await reloadList();
    });
  const moveTo = (to: string) =>
    run(async () => {
      if (!open) return;
      if (!(await flush())) return;
      const id = openRef.current?.id;
      if (!id) { setOpen((o) => (o ? { ...o, folder: to } : o)); return; }
      await api(`/notes/${box.id}/move`, 'POST', { ids: [id], folder: to });
      setOpen((o) => (o ? { ...o, folder: to } : o));
      await reloadList();
      onChanged();
    });

  const title = deleted ? 'Recently deleted' : folder ? folder.name : 'All notes';
  const shown = list ?? [];
  return (
    <div class={`notes${open ? ' has-open' : ''}`}>
      <section class="notes__list" aria-label="Notes">
        <header class="notes__head">
          <h1>{title}</h1>
          {!deleted && <Button variant="primary" onClick={() => void fresh()} title="New note"><Ic name="pencil" /> New note</Button>}
        </header>
        <form class="notes__search" role="search" onSubmit={(e) => { e.preventDefault(); setWords(typed.trim()); }}>
          <input type="search" placeholder="Search notes" value={typed} aria-label="Search notes"
                 onInput={(e) => { setTyped(e.currentTarget.value); if (!e.currentTarget.value) setWords(''); }} />
        </form>
        {listError && <Notice tone="error">{listError}</Notice>}
        {shown.some((n) => n.encrypted) && (
          <p class="notes__sealed muted small"><Ic name="lock" /> Your notes are encrypted like your mail, so only you can read them, here in Inbox. Apple Notes can't open them.</p>
        )}
        {list && !shown.length && (
          <EmptyState title={words ? 'No notes found' : deleted ? 'Nothing deleted' : 'No notes yet'}>
            {words ? <p>Try other words.</p> : deleted ? <p>Notes you delete wait here.</p> : <p>Press New note to start one.</p>}
          </EmptyState>
        )}
        <ul class="notes__items" role="list">
          {shown.map((n) => (
            <li key={n.uuid}>
              <button type="button" class={`note-row${open?.uuid === n.uuid ? ' is-open' : ''}`} onClick={() => void choose(n)}
                      draggable={!deleted} onDragStart={(e) => e.dataTransfer?.setData(NOTE_DRAG, JSON.stringify({ box: box.id, id: n.id }))}>
                <span class="note-row__title">{n.pinned && <><Ic name="pin" label="Pinned" /> </>}{n.encrypted || n.locked ? <><Ic name="lock" /> </> : ''}{n.title}</span>
                <span class="note-row__meta"><time dateTime={n.updated ?? undefined}>{shortWhen(n.updated)}</time> <span class="muted">{n.locked ? 'Locked' : n.encrypted ? 'Encrypted' : n.preview || 'No more text'}</span></span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section class="notes__open" aria-label="The note">
        {error && <Notice tone="error">{error}</Notice>}
        {unsaved && <Notice tone="warning">Your last changes aren't saved yet. {unsaved}</Notice>}
        {open ? (
          <>
            <div class="notes__tools">
              <button type="button" class="btn notes__back" onClick={shut} aria-label="Back to the notes"><Ic name="chevron-left" /> Notes</button>
              {open.deleted ? (
                <>
                  <Button busy={busy} onClick={() => void restore()}>Put back</Button>
                  <Button variant="danger" busy={busy} onClick={() => { if (confirm('Delete this note for good?')) void remove(); }}>Delete for good</Button>
                </>
              ) : (
                <>
                  <Button busy={busy} onClick={() => void pin()} disabled={!open.id} title={open.pinned ? 'Unpin' : 'Pin to the top'}><Ic name="pin" /> {open.pinned ? 'Unpin' : 'Pin'}</Button>
                  <select class="notes__move" value={open.folder ?? ''} aria-label="Folder" disabled={busy}
                          onChange={(e) => { const to = e.currentTarget.value; if (to) void moveTo(to); }}>
                    {folders.map((f) => <option key={f.id} value={f.id}>{'  '.repeat(f.depth)}{f.name}</option>)}
                  </select>
                  <Button busy={busy} onClick={() => void toggleLock()} title={open.locked ? 'Keep it readable without the passphrase' : 'Lock it with your mail passphrase'}>
                    {open.locked ? <><Ic name="unlock" /> Remove lock</> : <><Ic name="lock" /> Lock</>}
                  </Button>
                  <label class="btn notes__attach" title="Attach a file"><Ic name="attach" /> Attach<input type="file" multiple hidden onChange={(e) => { void attach(e.currentTarget.files); e.currentTarget.value = ''; }} /></label>
                  <Button variant="danger" busy={busy} onClick={() => void remove()} title="Delete (to Recently deleted)"><Ic name="trash" /> Delete</Button>
                </>
              )}
            </div>
            {needKey && (
              <Notice tone="warning" action={<Button onClick={() => navigate('/me/privacy')}>Set it up</Button>}>
                Locking a note uses your mail passphrase. Set one up first in My settings › Privacy.
              </Notice>
            )}
            {open.locked && <p class="notes__lockline muted small"><Ic name="lock" /> Locked: only you can read this note, with your mail passphrase. Apple Notes shows only its title.</p>}
            <NoteEditor key={open.uuid} initial={open.html} readOnly={open.deleted} onChange={(html) => typedNow(html)} onError={setError} />
            {open.attachments.length > 0 && (
              <ul class="attachments notes__files">
                {open.attachments.map((a) => (
                  <li key={a.blob_id}>
                    {a.url ? <a href={a.url} download={a.name}><Ic name="attach" /> {a.name}</a> : <span><Ic name="attach" /> {a.name}</span>} <span class="muted">{sizeText(a.size)}</span>
                    {!open.deleted && <> <button type="button" class="link-button" onClick={() => typedNow(open.html, open.attachments.filter((x) => x !== a))}>Remove</button></>}
                  </li>
                ))}
              </ul>
            )}
          </>
        ) : loading ? null : locked ? (
          <div class="notes__none">
            <div class="notes__locked">
              <p><Ic name="lock" /> <strong>{locked.title}</strong> is encrypted, like your mail.</p>
              <Button variant="primary" onClick={() => void choose(locked)}>Unlock to read</Button>
            </div>
          </div>
        ) : (
          <div class="notes__none"><p class="muted">{deleted ? 'Choose a note to put it back or delete it for good.' : 'Choose a note, or start a new one.'}</p></div>
        )}
      </section>
    </div>
  );
}

function sortNotes(list: NoteSummary[]): NoteSummary[] {
  return [...list].sort((a, b) => (a.pinned === b.pinned ? String(b.updated ?? '').localeCompare(String(a.updated ?? '')) : a.pinned ? -1 : 1));
}

const LOCKED_FILE = 'locked-note.asc';

/** Files that are only in this page (from a decrypted note) sent to the server again, so the
 * note can keep them. */
async function uploaded(box: string, list: Attached[]): Promise<Array<{ blob_id: string; name: string; type: string }>> {
  const out = [];
  for (const a of list) {
    if (a.blob_id) { out.push({ blob_id: a.blob_id, name: a.name, type: a.type }); continue; }
    const file = new File([await (await fetch(a.url!)).blob()], a.name, { type: a.type });
    const done = await upload<Uploaded>(`/mail/${box}/attachments`, file);
    out.push({ blob_id: done.blob_id, name: a.name, type: a.type });
  }
  return out;
}

function base64(bytes: Uint8Array): string {
  let text = '';
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text).replace(/.{76}/g, '$&\r\n');
}

/** A locked note as the server keeps it: a line saying it's locked, and everything else (the
 * text with its pictures, and its files) as one MIME message encrypted to the person's key. */
async function lockedBody(box: string, note: Open): Promise<{ html: string; attachments: Array<{ blob_id: string; name: string; type: string }> }> {
  const html = await keepable(note.html, true);
  const title = firstLine(note.html) || 'Locked note';
  const boundary = `locked-${newUuid()}`;
  const enc = new TextEncoder();
  const parts: string[] = [
    `--${boundary}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n${base64(enc.encode(html))}\r\n`,
  ];
  for (const a of note.attachments) {
    const own = a.url ? new URL(a.url, location.href) : null;
    if (!own) continue;
    const bytes = new Uint8Array(await (await reach(own.protocol === 'blob:' ? a.url! : own.pathname + own.search, { credentials: 'same-origin' })).arrayBuffer());
    const name = a.name.replace(/["\r\n]/g, '_');
    parts.push(`--${boundary}\r\nContent-Type: ${a.type || 'application/octet-stream'}; name="${name}"\r\nContent-Disposition: attachment; filename="${name}"\r\nContent-Transfer-Encoding: base64\r\n\r\n${base64(bytes)}\r\n`);
  }
  const mime = `Content-Type: multipart/mixed; boundary="${boundary}"\r\n\r\n${parts.join('')}--${boundary}--\r\n`;
  const locked = await (await reach(apiUrl('/me/privacy/key'), { credentials: 'same-origin' })).text();
  const armored = await (await pgp()).sealForMe(locked, enc.encode(mime));
  const done = await upload<Uploaded>(`/mail/${box}/attachments`, new File([armored], LOCKED_FILE, { type: 'application/pgp-encrypted' }));
  const shown = `<div>${title.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]!)}</div><div>🔒 This note is locked. Open it in Inbox, with your mail passphrase, to read it.</div>`;
  return { html: shown, attachments: [{ blob_id: done.blob_id, name: LOCKED_FILE, type: 'application/pgp-encrypted' }] };
}

/** Pictures that only this page can see (blob:, from a decrypted note) made part of the text again;
 * with `all`, the server's too (a locked note keeps its pictures inside the lock). */
async function keepable(html: string, all = false): Promise<string> {
  if (!html.includes('blob:') && !all) return html;
  const d = document.createElement('div');
  d.innerHTML = html;
  for (const img of Array.from(d.querySelectorAll('img'))) {
    const src = img.getAttribute('src') ?? '';
    const ours = all && /\/api\/v1\/mail\/[^/]+\/messages\/[^/]+\/blobs\//.test(src);
    if (!src.startsWith('blob:') && !ours) continue;
    const at = src.startsWith('blob:') ? src : (() => { const u = new URL(src, location.href); return u.pathname + u.search; })();
    const blob = await (await reach(at, { credentials: 'same-origin' })).blob();
    img.setAttribute('src', await new Promise<string>((done) => {
      const r = new FileReader();
      r.onload = () => done(String(r.result));
      r.readAsDataURL(blob);
    }));
  }
  return d.innerHTML;
}

/** A note's first line: its title (only that stays readable when a note is locked). The words of
 * the first innermost block (a line, a heading, one list item), up to its first line break. */
function firstLine(html: string): string {
  const d = document.createElement('div');
  d.innerHTML = html.replace(/<br\s*\/?>/gi, '\n');
  const BLOCK = /^(DIV|P|H[1-6]|LI|UL|OL|BLOCKQUOTE|PRE|TABLE|TR|TD|TH)$/;
  const first = (el: Element): string => {
    const blocks = Array.from(el.children).filter((c) => BLOCK.test(c.tagName));
    if (!blocks.length) return (el.textContent ?? '').split('\n').find((l) => l.trim())?.trim() ?? '';
    // Words before the first block count as a line of their own.
    for (const node of Array.from(el.childNodes)) {
      if (node.nodeType === Node.ELEMENT_NODE && BLOCK.test((node as Element).tagName)) {
        const found = first(node as Element);
        if (found) return found;
      } else {
        const found = (node.textContent ?? '').split('\n').find((l) => l.trim())?.trim();
        if (found) return found;
      }
    }
    return '';
  };
  return first(d).slice(0, 200);
}

function textOf(html: string): string {
  const d = document.createElement('div');
  d.innerHTML = html;
  return d.textContent ?? '';
}

// ---------------------------------------------------------------------------- the editor

/** The note itself: its first line shows as a title, as in Apple Notes. */
function NoteEditor({ initial, readOnly, onChange, onError }: {
  initial: string; readOnly: boolean; onChange: (html: string) => void; onError: (message: string | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const addPictures = async (files: File[]) => {
    onError(null);
    try {
      for (const file of files) {
        const src = await pictureData(file, 1600);
        box.current?.focus();
        document.execCommand('insertHTML', false, `<div><img src="${src}" alt="" style="max-width:100%"></div>`);
      }
      changed();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  };
  const picturesIn = (items: DataTransferItemList | FileList | null | undefined): File[] =>
    Array.from((items ?? []) as ArrayLike<File | DataTransferItem>)
      .map((it) => (it instanceof File ? it : it.kind === 'file' ? it.getAsFile() : null))
      .filter((f): f is File => Boolean(f && f.type.startsWith('image/')));
  useEffect(() => {
    if (!box.current) return;
    box.current.innerHTML = initial || '<div><br></div>';
    if (!readOnly) {
      box.current.focus();
      if (!initial) placeCaret(box.current);
    }
  }, []);
  const changed = () => box.current && onChange(box.current.innerHTML);
  const run = (command: string, value?: string) => {
    box.current?.focus();
    document.execCommand(command, false, value);
    changed();
  };
  const block = (tag: string) => run('formatBlock', tag);
  const checklist = () => {
    box.current?.focus();
    const list = closest('ul');
    if (list?.classList.contains('checklist')) {
      document.execCommand('insertUnorderedList');
    } else {
      if (!list) document.execCommand('insertUnorderedList');
      closest('ul')?.classList.add('checklist');
    }
    changed();
  };
  const tools = useMemo(() => [
    ['Title', () => block('h1')], ['Heading', () => block('h2')], ['Body', () => block('div')],
  ] as const, []);
  return (
    <div class="note-editor">
      {!readOnly && (
        <div class="note-editor__tools" role="toolbar" aria-label="Formatting">
          {tools.map(([name, act]) => <button key={name} type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={act}>{name}</button>)}
          <span class="note-editor__gap" />
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('bold')} aria-label="Bold"><b>B</b></button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('italic')} aria-label="Italic"><i>I</i></button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('underline')} aria-label="Underline"><u>U</u></button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('strikeThrough')} aria-label="Strikethrough"><s>S</s></button>
          <span class="note-editor__gap" />
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={checklist} aria-label="Checklist"><Ic name="checklist" /> Checklist</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('insertUnorderedList')} aria-label="Bulleted list">• List</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('insertOrderedList')} aria-label="Numbered list">1. List</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => block('blockquote')} aria-label="Quote"><Ic name="quote" /> Quote</button>
          <span class="note-editor__gap" />
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => picker.current?.click()} aria-label="Picture"><Ic name="picture" /> Picture</button>
          <input ref={picker} type="file" accept="image/png,image/jpeg,image/gif,image/webp" multiple hidden
                 onChange={(e) => { void addPictures(picturesIn(e.currentTarget.files)); e.currentTarget.value = ''; }} />
        </div>
      )}
      <div ref={box} class="note-editor__text" contentEditable={!readOnly} role="textbox" aria-multiline="true" aria-label="Note"
           onInput={changed}
           onPaste={(e) => {
             const found = picturesIn(e.clipboardData?.items);
             if (!found.length || readOnly) return;
             e.preventDefault();
             void addPictures(found);
           }}
           onDrop={(e) => {
             const found = picturesIn(e.dataTransfer?.files);
             if (!found.length || readOnly) return;
             e.preventDefault();
             void addPictures(found);
           }}
           onClick={(e) => {
             // A tick in a checklist: a click in front of the item.
             const li = (e.target as HTMLElement).closest('li');
             if (readOnly || !li || !li.parentElement?.classList.contains('checklist')) return;
             if (e.clientX - li.getBoundingClientRect().left > 26) return;
             li.classList.toggle('done');
             changed();
           }} />
    </div>
  );
}

function closest(tag: string): HTMLElement | null {
  const node = window.getSelection()?.anchorNode ?? null;
  const el = node instanceof HTMLElement ? node : node?.parentElement ?? null;
  return el?.closest(tag) ?? null;
}

function placeCaret(el: HTMLElement): void {
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(true);
  const sel = window.getSelection();
  sel?.removeAllRanges();
  sel?.addRange(range);
}

// ---------------------------------------------------------------------------- folders

function FolderBox({ title, initial, save, remove, onClose }: {
  title: string; initial: string; save: (name: string) => Promise<void>; remove?: () => Promise<void>; onClose: () => void;
}) {
  const [name, setName] = useState(initial);
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();
  return (
    <Modal title={title} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await save(name.trim()); onClose(); }); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>Name</span><input value={name} autoFocus required maxLength={100} onInput={(e) => setName(e.currentTarget.value)} /></label>
          {asking && <Notice tone="warning">Delete this folder? Its notes go to Recently deleted.</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
          {remove && (asking
            ? <Button variant="danger" busy={busy} onClick={() => void run(async () => { await remove(); onClose(); })}>Yes, delete it</Button>
            : <Button variant="danger" onClick={() => setAsking(true)}>Delete folder…</Button>)}
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </form>
    </Modal>
  );
}
