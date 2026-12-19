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
 * The address says where: /notes (all notes), /notes/<folder>, /notes/deleted.
 */

import { Button, EmptyState, Modal, Notice, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { api, type MyBox } from '../api';
import { navigate } from '../router';
import { describe, useAction, useLoad } from '../ui';
import { openSealed } from '../crypto/unlock';
import { Screen, rememberPlace } from './Shell';

export interface NoteFolder { id: string; name: string; depth: number; parent: string | null; count: number }
export interface NoteSummary {
  id: string; uuid: string; title: string; preview: string; updated: string | null;
  pinned: boolean; folder: string | null; deleted: boolean; encrypted: boolean;
}
interface Note extends NoteSummary { html: string; encrypted_url: string | null }

/** The note being written: what the editor holds, and what's been saved of it. */
interface Open {
  /** The copy on the server it replaces when saved (none for a new note not yet saved). */
  id: string | null;
  uuid: string;
  folder: string | null;
  pinned: boolean;
  html: string;
  deleted: boolean;
}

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
  const box = boxes.state === 'ready' ? boxes.data.data[0] ?? null : null;
  const [again, setAgain] = useState(0);
  const [folders, reloadFolders] = useLoad(
    () => (box ? api<{ data: NoteFolder[] }>(`/notes/${box.id}/folders`) : Promise.resolve({ data: [] as NoteFolder[] })),
    [box?.id, again],
  );
  const all = folders.state === 'ready' ? folders.data.data : [];
  const where = path.split('/')[2] ?? '';
  const deleted = where === 'deleted';
  const folder = deleted ? null : all.find((f) => f.id === decodeURIComponent(where)) ?? null;
  useEffect(() => rememberPlace('notes', path), [path]);

  const [making, setMaking] = useState(false);
  const [editing, setEditing] = useState<NoteFolder | null>(null);
  const refresh = () => { setAgain((n) => n + 1); reloadFolders(); };

  const left: PanelContent = {
    title: 'Notes',
    body: (
      <div class="folders notes-side">
        <ul class="notes-folders">
          <li>
            <a href="#" class={`folder${!folder && !deleted ? ' is-active' : ''}`} onClick={(e) => { e.preventDefault(); navigate('/notes'); }}>
              <span class="folder__name">🗒 All notes</span>
            </a>
          </li>
          {all.map((f) => (
            <li key={f.id} style={f.depth ? { paddingLeft: `${Math.min(f.depth, 6) * 14}px` } : undefined}>
              <a href="#" class={`folder${folder?.id === f.id ? ' is-active' : ''}`}
                 onClick={(e) => { e.preventDefault(); navigate(`/notes/${encodeURIComponent(f.id)}`); }}>
                <span class="folder__name">📁 {f.name}</span>
                {f.count > 0 && <span class="folder__count folder__count--quiet">{f.count}</span>}
              </a>
              {f.depth > 0 && <button type="button" class="folder__edit" aria-label={`Rename or delete ${f.name}`} onClick={() => setEditing(f)}>⋯</button>}
            </li>
          ))}
          <li>
            <a href="#" class={`folder${deleted ? ' is-active' : ''}`} onClick={(e) => { e.preventDefault(); navigate('/notes/deleted'); }}>
              <span class="folder__name">🗑 Recently deleted</span>
            </a>
          </li>
        </ul>
        <button type="button" class="link-button" disabled={!box} onClick={() => setMaking(true)}>+ New folder</button>
      </div>
    ),
  };

  if (boxes.state === 'error') return <Screen path={path} left={left}><Notice tone="error">{boxes.error}</Notice></Screen>;
  return (
    <Screen path={path} left={left}>
      {box && folders.state === 'ready' && (
        <NotesPane key={`${box.id}:${where}`} box={box} folder={folder} root={all[0] ?? null} folders={all} deleted={deleted}
                   onChanged={refresh} />
      )}
      {(boxes.state === 'loading' || folders.state === 'loading') && <p class="muted">Loading…</p>}
      {folders.state === 'error' && <Notice tone="error">{folders.error}</Notice>}
      {making && box && (
        <FolderBox title="New folder" initial="" onClose={() => setMaking(false)}
                   save={async (name) => {
                     const r = await api<{ id: string }>(`/notes/${box.id}/folders`, 'POST', { name, parent: folder?.id ?? null });
                     refresh();
                     navigate(`/notes/${encodeURIComponent(r.id)}`);
                   }} />
      )}
      {editing && box && (
        <FolderBox title={`Folder: ${editing.name}`} initial={editing.name} onClose={() => setEditing(null)}
                   save={async (name) => { await api(`/notes/${box.id}/folders/${editing.id}`, 'PATCH', { name }); refresh(); }}
                   remove={async () => {
                     await api(`/notes/${box.id}/folders/${editing.id}`, 'DELETE');
                     refresh();
                     navigate('/notes');
                   }} />
      )}
    </Screen>
  );
}

function NotesPane({ box, folder, root, folders, deleted, onChanged }: {
  box: MyBox; folder: NoteFolder | null; root: NoteFolder | null; folders: NoteFolder[]; deleted: boolean; onChanged: () => void;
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
  useEffect(() => { void reloadList(); }, [folder?.id, deleted, words]);

  // ---- saving as you type
  const saver = useRef<{ timer: number | null; pending: Open | null; running: Promise<void> | null }>({ timer: null, pending: null, running: null });
  const openRef = useRef<Open | null>(null);
  openRef.current = open;

  const flush = async (): Promise<void> => {
    const s = saver.current;
    if (s.timer) { clearTimeout(s.timer); s.timer = null; }
    if (s.running) await s.running;
    const note = s.pending;
    s.pending = null;
    if (!note) return;
    s.running = (async () => {
      try {
        const empty = !textOf(note.html).trim();
        if (empty && !note.id) return; // a new note with nothing in it isn't kept
        const saved = await api<NoteSummary>(`/notes/${box.id}`, 'PUT', {
          html: note.html, uuid: note.uuid, folder: note.folder, pinned: note.pinned, replaces: note.id,
        });
        if (openRef.current?.uuid === note.uuid) setOpen((o) => (o && o.uuid === note.uuid ? { ...o, id: saved.id } : o));
        // Later changes made while this one was saving replace this copy.
        if (s.pending && s.pending.uuid === note.uuid) s.pending = { ...s.pending, id: saved.id };
        setList((l) => {
          const rest = (l ?? []).filter((n) => n.uuid !== saved.uuid);
          return deleted ? rest : sortNotes([saved, ...rest]);
        });
        onChangedQuietly();
      } catch (e) {
        setError(describe(e));
      } finally {
        s.running = null;
      }
    })();
    await s.running;
  };
  const changedFolders = useRef(false);
  const onChangedQuietly = () => { changedFolders.current = true; };
  useEffect(() => () => { void flush().then(() => changedFolders.current && onChanged()); }, []);

  const typedNow = (html: string) => {
    if (!open) return;
    const next = { ...open, html };
    setOpen(next);
    const s = saver.current;
    s.pending = { ...next, id: s.pending?.uuid === next.uuid ? s.pending.id : next.id };
    if (s.timer) clearTimeout(s.timer);
    s.timer = window.setTimeout(() => void flush(), 700);
  };

  const choose = async (n: NoteSummary) => {
    await flush();
    setLoading(true);
    setError(null);
    try {
      const got = await api<Note>(`/notes/${box.id}/${n.id}`);
      let html = got.html;
      setLocked(null);
      if (got.encrypted_url) {
        // Only I can read my mail is on: the note is encrypted too, and opens here, in the browser.
        const opened = await openSealed(got.encrypted_url, true);
        if (!opened) { setOpen(null); setLocked(n); return; }
        html = opened.html;
      }
      setOpen({ id: got.id, uuid: got.uuid, folder: got.folder, pinned: got.pinned, html, deleted: got.deleted });
    } catch (e) {
      setError(describe(e));
      void reloadList();
    } finally {
      setLoading(false);
    }
  };
  const fresh = async () => {
    await flush();
    setOpen({ id: null, uuid: newUuid(), folder: folder?.id ?? root?.id ?? null, pinned: false, html: '', deleted: false });
  };
  const remove = () =>
    run(async () => {
      if (!open) return;
      await flush();
      const id = saver.current.pending?.id ?? open.id;
      if (id) await api(`/notes/${box.id}/delete`, 'POST', { ids: [id] });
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
      await flush();
      const id = openRef.current?.id;
      if (!id) return;
      await api(`/notes/${box.id}/${id}/pin`, 'POST', { pinned: !open.pinned });
      setOpen((o) => (o ? { ...o, pinned: !o.pinned } : o));
      await reloadList();
    });
  const moveTo = (to: string) =>
    run(async () => {
      if (!open) return;
      await flush();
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
          {!deleted && <Button variant="primary" onClick={() => void fresh()} title="New note">✎ New note</Button>}
        </header>
        <form class="notes__search" role="search" onSubmit={(e) => { e.preventDefault(); setWords(typed.trim()); }}>
          <input type="search" placeholder="Search notes" value={typed} aria-label="Search notes"
                 onInput={(e) => { setTyped(e.currentTarget.value); if (!e.currentTarget.value) setWords(''); }} />
        </form>
        {listError && <Notice tone="error">{listError}</Notice>}
        {shown.some((n) => n.encrypted) && (
          <p class="notes__sealed muted small">🔒 Your notes are encrypted like your mail, so only you can read them, here in Inbox. Apple Notes can't open them.</p>
        )}
        {list && !shown.length && (
          <EmptyState title={words ? 'No notes found' : deleted ? 'Nothing deleted' : 'No notes yet'}>
            {words ? <p>Try other words.</p> : deleted ? <p>Notes you delete wait here.</p> : <p>Press New note to start one.</p>}
          </EmptyState>
        )}
        <ul class="notes__items" role="list">
          {shown.map((n) => (
            <li key={n.uuid}>
              <button type="button" class={`note-row${open?.uuid === n.uuid ? ' is-open' : ''}`} onClick={() => void choose(n)}>
                <span class="note-row__title">{n.pinned && <span aria-label="Pinned">📌 </span>}{n.encrypted ? '🔒 ' : ''}{n.title}</span>
                <span class="note-row__meta"><time dateTime={n.updated ?? undefined}>{shortWhen(n.updated)}</time> <span class="muted">{n.encrypted ? 'Encrypted' : n.preview || 'No more text'}</span></span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section class="notes__open" aria-label="The note">
        {error && <Notice tone="error">{error}</Notice>}
        {open ? (
          <>
            <div class="notes__tools">
              <button type="button" class="btn notes__back" onClick={() => void flush().then(() => setOpen(null))} aria-label="Back to the notes">‹ Notes</button>
              {open.deleted ? (
                <>
                  <Button busy={busy} onClick={() => void restore()}>Put back</Button>
                  <Button variant="danger" busy={busy} onClick={() => { if (confirm('Delete this note for good?')) void remove(); }}>Delete for good</Button>
                </>
              ) : (
                <>
                  <Button busy={busy} onClick={() => void pin()} disabled={!open.id} title={open.pinned ? 'Unpin' : 'Pin to the top'}>{open.pinned ? '📌 Unpin' : '📌 Pin'}</Button>
                  <select class="notes__move" value={open.folder ?? ''} aria-label="Folder" disabled={busy}
                          onChange={(e) => { const to = e.currentTarget.value; if (to) void moveTo(to); }}>
                    {folders.map((f) => <option key={f.id} value={f.id}>{'  '.repeat(f.depth)}{f.name}</option>)}
                  </select>
                  <Button variant="danger" busy={busy} onClick={() => void remove()} title="Delete (to Recently deleted)">🗑 Delete</Button>
                </>
              )}
            </div>
            <NoteEditor key={open.uuid} initial={open.html} readOnly={open.deleted} onChange={typedNow} />
          </>
        ) : loading ? null : locked ? (
          <div class="notes__none">
            <div class="notes__locked">
              <p>🔒 <strong>{locked.title}</strong> is encrypted, like your mail.</p>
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

function textOf(html: string): string {
  const d = document.createElement('div');
  d.innerHTML = html;
  return d.textContent ?? '';
}

// ---------------------------------------------------------------------------- the editor

/** The note itself: its first line shows as a title, as in Apple Notes. */
function NoteEditor({ initial, readOnly, onChange }: { initial: string; readOnly: boolean; onChange: (html: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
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
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={checklist} aria-label="Checklist">☑ Checklist</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('insertUnorderedList')} aria-label="Bulleted list">• List</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => run('insertOrderedList')} aria-label="Numbered list">1. List</button>
          <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={() => block('blockquote')} aria-label="Quote">❝ Quote</button>
        </div>
      )}
      <div ref={box} class="note-editor__text" contentEditable={!readOnly} role="textbox" aria-multiline="true" aria-label="Note"
           onInput={changed}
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
