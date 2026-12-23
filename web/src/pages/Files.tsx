/**
 * Files (design §5). On the left, the folder tree of each space (My files, then the teams', then
 * anything shared), with Upload and New folder; the storage used at the bottom. In the middle,
 * the open folder: its folders first, then its files, a page at a time, with tick boxes to move,
 * download or delete several. Drop files (or whole folders) anywhere in the middle to upload
 * them there. Click a file to see it in a pop-up.
 *
 * The address says where: /files/<space>/<folder> (or /files for the top of My files).
 */

import { Ic, type IconName } from '../icons';
import { Button, EmptyState, Modal, Notice, ServerPages, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import {
  ApiError, api, filesUrl, uploadFile, type FileNode, type FilePage, type FolderRef, type Space, type Spaces,
} from '../api';
import { navigate } from '../router';
import { describe, useAction, useLoad } from '../ui';
import { Screen, rememberPlace } from './Shell';
import { emailFiles } from './Mail';
import { ShareBox } from '../files/Share';

const UPLOAD = 52; // room kept under the list for the Upload button
const ROW = 41;

export function sizeText(n: number | null | undefined): string {
  if (n === null || n === undefined) return '';
  const k = 1024;
  if (n < k) return `${n} B`;
  if (n < k ** 2) return `${Math.round((n / k) * 10) / 10} KB`;
  if (n < k ** 3) return `${Math.round((n / k ** 2) * 10) / 10} MB`;
  return `${Math.round((n / k ** 3) * 10) / 10} GB`;
}

function iconName(n: FileNode): IconName {
  if (n.folder) return 'folder';
  const t = n.type ?? '';
  if (t.startsWith('image/')) return 'picture';
  if (t === 'application/pdf') return 'file-pdf';
  if (t.startsWith('video/')) return 'film';
  if (t.startsWith('audio/')) return 'music';
  if (/sheet|excel|csv/.test(t)) return 'sheet';
  if (/presentation|powerpoint/.test(t)) return 'slides';
  if (/word|document|text/.test(t)) return 'file-text';
  if (/zip|compressed|tar/.test(t)) return 'zip';
  return 'file';
}

const icon = (n: FileNode) => <Ic name={iconName(n)} />;

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

/** `/files/b/c` → `b.c`; `/files` → the person's own space, top level. */
function folderFrom(path: string, mine: string | undefined): string | null {
  const parts = path.split('/').filter(Boolean).slice(1);
  if (!parts.length) return mine ? `${mine}.` : null;
  return `${decodeURIComponent(parts[0]!)}.${parts[1] ? decodeURIComponent(parts[1]) : ''}`;
}
export const folderHref = (id: string) => {
  const [space, item] = [id.slice(0, id.indexOf('.')), id.slice(id.indexOf('.') + 1)];
  return `/files/${encodeURIComponent(space)}${item ? `/${encodeURIComponent(item)}` : ''}`;
};

interface Upload { key: string; name: string; done: number; error?: string }
interface Pending { file: File; path: string }

export function FilesScreen({ path }: { path: string }) {
  const [spacesLoad, reloadSpaces] = useLoad(() => api<Spaces>('/files/spaces'), []);
  const spaces = spacesLoad.state === 'ready' ? spacesLoad.data.data : [];
  const mine = spaces.find((s) => s.kind === 'mine')?.id;
  const folder = folderFrom(path, mine);
  const space = folder ? spaces.find((s) => s.id === folder.slice(0, folder.indexOf('.'))) : undefined;
  useEffect(() => { if (folder) rememberPlace('files', folderHref(folder)); }, [folder]);

  const [again, setAgain] = useState(0);
  const refresh = () => { setAgain((n) => n + 1); reloadSpaces(); };
  const [crumbs, setCrumbs] = useState<FilePage['path']>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [shownFolders, setShownFolders] = useState<Set<string>>(new Set());
  const [nameOf, setNameOf] = useState<Map<string, string>>(new Map());
  useEffect(() => setSelected(new Set()), [folder]);
  const [search, setSearch] = useState('');
  const [found, setFound] = useState<FileNode[] | null>(null);
  useEffect(() => { setSearch(''); setFound(null); }, [folder]);

  const [opened, setOpened] = useState<FileNode | null>(null);
  const [making, setMaking] = useState(false);
  const [moving, setMoving] = useState<string[] | null>(null);
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();

  // ---- uploads
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [clash, setClash] = useState<{ pending: Pending[]; name: string; into: string } | null>(null);
  const [sort, setSort] = useState<'name' | 'size' | 'modified'>('name');
  const [sharing, setSharing] = useState<{ id: string; name: string } | null>(null);
  const [dropOn, setDropOn] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const maxUpload = spacesLoad.state === 'ready' ? spacesLoad.data.max_upload : 50_000_000;

  const send = async (items: Pending[], onClash: 'ask' | 'replace' | 'keep' = 'ask', into: string | null = folder) => {
    if (!into) return;
    for (let i = 0; i < items.length; i++) {
      const { file, path: rel } = items[i]!;
      const key = `${Date.now()}-${i}-${file.name}`;
      if (file.size > maxUpload) {
        setUploads((u) => [...u, { key, name: file.name, done: 0, error: `bigger than ${Math.round(maxUpload / 1_000_000)} MB, the most one file can be` }]);
        continue;
      }
      setUploads((u) => [...u, { key, name: rel || file.name, done: 0 }]);
      try {
        await uploadFile({ folder: into, path: rel, on_clash: onClash }, file, (d) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, done: d } : x))));
        setUploads((u) => u.filter((x) => x.key !== key));
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          setUploads((u) => u.filter((x) => x.key !== key));
          setClash({ pending: items.slice(i), name: rel || file.name, into });
          refresh();
          return;
        }
        setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: describe(e) } : x)));
      }
    }
    refresh();
  };

  const fromDrop = async (data: DataTransfer): Promise<Pending[]> => {
    const out: Pending[] = [];
    const entries = Array.from(data.items ?? []).map((it) => (it as DataTransferItem & { webkitGetAsEntry?: () => FileSystemEntry | null }).webkitGetAsEntry?.() ?? null);
    if (entries.some((e) => e?.isDirectory)) {
      const walk = async (entry: FileSystemEntry, prefix: string): Promise<void> => {
        if (entry.isFile) {
          const file = await new Promise<File>((ok, fail) => (entry as FileSystemFileEntry).file(ok, fail));
          out.push({ file, path: prefix + file.name });
        } else if (entry.isDirectory) {
          const reader = (entry as FileSystemDirectoryEntry).createReader();
          let batch: FileSystemEntry[];
          do {
            batch = await new Promise<FileSystemEntry[]>((ok, fail) => reader.readEntries(ok, fail));
            for (const child of batch) await walk(child, `${prefix}${entry.name}/`);
          } while (batch.length);
        }
      };
      for (const e of entries) if (e) await walk(e, '');
      return out;
    }
    return Array.from(data.files).map((file) => ({ file, path: '' }));
  };

  // ---- the list
  const writable = space?.can_write ?? false;
  const of = `${folder}|${again}|${sort}`;
  const mineHere = space?.kind === 'mine' && folder !== null && !folder.endsWith('.');
  const mineSpace = space?.kind === 'mine';
  const sharedWithMe = space?.id === '~shared';
  const ids = [...selected];
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const remove = () =>
    run(async () => {
      await api('/files/delete', 'POST', { ids });
      setAsking(false);
      setSelected(new Set());
      refresh();
    });
  const doSearch = () =>
    run(async () => {
      if (!search.trim() || !space) { setFound(null); return; }
      const r = await api<{ data: FileNode[] }>(`/files/search/${encodeURIComponent(space.id)}?q=${encodeURIComponent(search.trim())}`);
      setFound(r.data);
    });

  const left: PanelContent = {
    title: 'Files',
    body: (
      <div class="files-side">
        <div class="files-side__buttons">
          <Button variant="primary" disabled={!writable} onClick={() => picker.current?.click()}><Ic name="upload" /> Upload</Button>
          <Button disabled={!writable} onClick={() => setMaking(true)}>+ New folder</Button>
        </div>
        {spaces.map((s) => (
          <SpaceTree key={s.id} space={s} current={folder} trail={crumbs.map((c) => c.id)} again={again} />
        ))}
        {spacesLoad.state === 'ready' && spacesLoad.data.storage && <Storage {...spacesLoad.data.storage} />}
      </div>
    ),
  };

  if (spacesLoad.state === 'error') return <Screen path={path} left={left}><Notice tone="error">{spacesLoad.error}</Notice></Screen>;
  return (
    <Screen path={path} left={left}>
      <input ref={picker} type="file" multiple hidden onChange={(e) => {
        const list = Array.from(e.currentTarget.files ?? []);
        e.currentTarget.value = '';
        void send(list.map((file) => ({ file, path: '' })));
      }} />
      {writable && <button type="button" class="btn btn--primary phone-write" onClick={() => picker.current?.click()}><Ic name="upload" /> Upload</button>}
      <div class={`files${dragging ? ' is-dropping' : ''}`}
           onDragOver={(e) => { if (!writable) return; e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'; setDragging(true); }}
           onDragLeave={(e) => { if (e.currentTarget === e.target || !(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node)) setDragging(false); }}
           onDrop={(e) => {
             e.preventDefault();
             setDragging(false);
             if (!writable || !e.dataTransfer) return;
             void fromDrop(e.dataTransfer).then((items) => send(items));
           }}>
        <header class="files__head">
          <nav class="files__path" aria-label="Where">
            {space && <a href="#" onClick={(e) => { e.preventDefault(); navigate(folderHref(`${space.id}.`)); }}>{space.name}</a>}
            {crumbs.map((c) => (
              <span key={c.id}> › <a href="#" onClick={(e) => { e.preventDefault(); navigate(folderHref(c.id)); }}>{c.name}</a></span>
            ))}
          </nav>
          <div class="files__tools">
          {mineHere && folder && <Button onClick={() => setSharing({ id: folder, name: crumbs[crumbs.length - 1]?.name ?? 'this folder' })}>Share…</Button>}
          <form class="files__search" role="search" onSubmit={(e) => { e.preventDefault(); void doSearch(); }}>
            <input type="search" placeholder={`Find by name in ${space?.name ?? "Files"}`} value={search}
                   onInput={(e) => { setSearch(e.currentTarget.value); if (!e.currentTarget.value) setFound(null); }} />
          </form>
          </div>
        </header>
        {error && <Notice tone="error">{error}</Notice>}
        {uploads.length > 0 && (
          <ul class="uploads">
            {uploads.map((u) => (
              <li key={u.key} class={u.error ? 'is-failed' : ''}>
                <span class="uploads__name">{u.name}</span>
                {u.error ? <span class="uploads__error">Not uploaded: {u.error}</span>
                  : <span class="uploads__bar"><i style={{ width: `${Math.round(u.done * 100)}%` }} /></span>}
                {u.error && <button type="button" class="link-button" onClick={() => setUploads((x) => x.filter((y) => y.key !== u.key))}>OK</button>}
              </li>
            ))}
          </ul>
        )}
        {found ? (
          <SearchResults found={found} onOpen={setOpened} onClose={() => { setFound(null); setSearch(''); }} />
        ) : folder && (
          <ServerPages<FileNode>
            of={of}
            row={ROW}
            head={writable ? 38 + UPLOAD : 38}
            load={async (limit, offset) => {
              const got = await api<FilePage>(`/files/list/${encodeURIComponent(folder)}?position=${offset}&limit=${Math.min(limit, 200)}&sort=${sort}`);
              setCrumbs(got.path);
              setShownFolders(new Set(got.data.filter((n) => n.folder).map((n) => n.id)));
              setNameOf(new Map(got.data.map((n) => [n.id, n.name])));
              return got;
            }}
            problem={describe}
            empty={writable
              ? <EmptyState title="Nothing here yet"><p>Drop files here to upload them, or press Upload.</p></EmptyState>
              : <EmptyState title="Nothing here" />}
          >
            {(nodes) => (
              <table class="table files__table">
                <thead><tr>
                  <th class="files__tick">
                    <input type="checkbox" aria-label="Select all" checked={nodes.length > 0 && nodes.every((n) => selected.has(n.id))}
                           onChange={(e) => setSelected(e.currentTarget.checked ? new Set(nodes.map((n) => n.id)) : new Set())} />
                  </th>
                  <SortHead label="Name" by="name" sort={sort} onSort={setSort} />
                  <SortHead label="Size" by="size" sort={sort} onSort={setSort} cls="files__size" />
                  <SortHead label="Changed" by="modified" sort={sort} onSort={setSort} cls="files__when" />
                </tr></thead>
                <tbody>
                  {nodes.map((n) => (
                    <tr key={n.id} class={`${selected.has(n.id) ? 'is-selected' : ''}${dropOn === n.id ? ' is-drop-target' : ''}`}
                        onDragOver={n.folder && writable ? (e) => { e.preventDefault(); e.stopPropagation(); setDragging(true); setDropOn(n.id); } : undefined}
                        onDragLeave={n.folder ? () => setDropOn((d) => (d === n.id ? null : d)) : undefined}
                        onDrop={n.folder && writable ? (e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setDragging(false);
                          setDropOn(null);
                          if (e.dataTransfer) void fromDrop(e.dataTransfer).then((items) => send(items, 'ask', n.id));
                        } : undefined}>
                      <td class="files__tick"><input type="checkbox" checked={selected.has(n.id)} onChange={() => toggle(n.id)} aria-label={`Select ${n.name}`} /></td>
                      <td>
                        <button type="button" class="files__name" onClick={() => (n.folder ? navigate(folderHref(n.id)) : setOpened(n))}>
                          <span aria-hidden="true">{icon(n)}</span> {n.name}
                          {n.shared && <span class="files__mark" title="Shared with people" aria-label="Shared with people"><Ic name="users" /></span>}
                          {n.link && <span class="files__mark" title="Anyone with the link can open it" aria-label="Anyone with the link"><Ic name="link" /></span>}
                        </button>
                        {n.where && sharedWithMe && <div class="muted small">{n.where}</div>}
                      </td>
                      <td class="files__size">{n.folder ? '' : sizeText(n.size)}</td>
                      <td class="files__when">{when(n.modified)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </ServerPages>
        )}
        {!found && writable && (
          <div class="files__upload"><Button variant="primary" onClick={() => picker.current?.click()}><Ic name="upload" /> Upload</Button></div>
        )}
        {selected.size > 0 && (
          <div class="actions files__actions">
            <span class="muted">{selected.size} chosen</span>
            {mineSpace && selected.size === 1 && (
              <Button onClick={() => { const id = ids[0]!; setSharing({ id, name: nameOf.get(id) ?? 'this' }); }}>Share…</Button>
            )}
            {writable && <Button onClick={() => setMoving(ids)}>Move…</Button>}
            <a class="btn" href={filesUrl(`/files/zip?ids=${encodeURIComponent(ids.join(','))}`)} download>Download</a>
            {selected.size <= 20 && !sharedWithMe && (
              <Button disabled={ids.some((id) => shownFolders.has(id))} title={ids.some((id) => shownFolders.has(id)) ? 'Folders can’t be emailed: download them as a zip' : undefined}
                      onClick={() => emailFiles(ids)}>Email</Button>
            )}
            {writable && (asking
              ? <><Button variant="danger" busy={busy} onClick={() => void remove()}>Yes, delete {selected.size}</Button><Button onClick={() => setAsking(false)}>Keep</Button></>
              : <Button variant="danger" onClick={() => setAsking(true)}>Delete…</Button>)}
          </div>
        )}
        {asking && <Notice tone="warning">Delete {selected.size === 1 ? 'this' : `these ${selected.size}`}, and everything in any folders? There's no bin: it's gone for good.</Notice>}
        {dragging && !dropOn && <div class="files__drop" aria-hidden="true">Drop to upload to {crumbs[crumbs.length - 1]?.name ?? space?.name}</div>}
      </div>
      {sharing && <ShareBox id={sharing.id} name={sharing.name} onClose={(changed) => { setSharing(null); if (changed) refresh(); }} />}
      {making && folder && (
        <NameBox title="New folder" label="Name" initial="" onClose={() => setMaking(false)}
                 save={async (name) => { const r = await api<{ id: string }>('/files/folders', 'POST', { parent: folder, name }); refresh(); navigate(folderHref(r.id)); }} />
      )}
      {opened && (
        <FileBox node={opened} writable={writable} onClose={() => setOpened(null)} onChanged={refresh}
                 onMove={() => { setMoving([opened.id]); setOpened(null); }}
                 onShare={mineSpace && !sharedWithMe ? () => { setSharing({ id: opened.id, name: opened.name }); setOpened(null); } : undefined}
                 canEmail={!sharedWithMe} />
      )}
      {moving && space && (
        <MoveBox space={space} ids={moving} onClose={(moved) => { setMoving(null); if (moved) { setSelected(new Set()); refresh(); } }} />
      )}
      {clash && (
        <Modal title={`${clash.name} is already here`} onClose={() => setClash(null)}>
          <div class="ui-modal__body"><p>There's already a file called {clash.name} in this folder.</p></div>
          <div class="ui-modal__foot">
            <Button variant="primary" onClick={() => { const { pending, into } = clash; setClash(null); void send(pending, 'replace', into); }}>Replace it</Button>
            <Button onClick={() => { const { pending, into } = clash; setClash(null); void send(pending, 'keep', into); }}>Keep both</Button>
            <Button onClick={() => { const { pending, into } = clash; setClash(null); if (pending.length > 1) void send(pending.slice(1), 'ask', into); }}>Skip it</Button>
          </div>
        </Modal>
      )}
    </Screen>
  );
}

function SortHead({ label, by, sort, onSort, cls }: { label: string; by: 'name' | 'size' | 'modified'; sort: string; onSort: (by: 'name' | 'size' | 'modified') => void; cls?: string }) {
  return (
    <th class={cls} aria-sort={sort === by ? (by === 'name' ? 'ascending' : 'descending') : undefined}>
      <button type="button" class="files__sort" onClick={() => onSort(by)}>{label}{sort === by ? (by === 'name' ? ' ▲' : ' ▼') : ''}</button>
    </th>
  );
}

function SearchResults({ found, onOpen, onClose }: { found: FileNode[]; onOpen: (n: FileNode) => void; onClose: () => void }) {
  return (
    <div class="files-found">
      <div class="files-found__head"><span class="muted">{found.length ? `${found.length} found` : 'Nothing found by that name'}</span>
        <button type="button" class="link-button" onClick={onClose}>Back to the folder</button></div>
      <table class="table files__table">
        <tbody>
          {found.map((n) => (
            <tr key={n.id}>
              <td>
                <button type="button" class="files__name" onClick={() => (n.folder ? navigate(folderHref(n.id)) : onOpen(n))}>
                  <span aria-hidden="true">{icon(n)}</span> {n.name}
                </button>
                {n.where && <div class="muted small">{n.where}</div>}
              </td>
              <td class="files__size">{n.folder ? '' : sizeText(n.size)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------------------- the tree

function SpaceTree({ space, current, trail, again }: { space: Space; current: string | null; trail: string[]; again: number }) {
  const here = current?.startsWith(`${space.id}.`) ?? false;
  const [open, setOpen] = useState(space.kind === 'mine' || here);
  useEffect(() => { if (here) setOpen(true); }, [here]);
  const [tree] = useLoad(() => (open ? api<{ data: FolderRef[] }>(`/files/tree/${encodeURIComponent(space.id)}`) : Promise.resolve({ data: [] })), [open, again]);
  const folders = tree.state === 'ready' ? tree.data.data : [];
  const byParent = useMemo(() => {
    const m = new Map<string, FolderRef[]>();
    folders.forEach((f) => m.set(f.parent, [...(m.get(f.parent) ?? []), f]));
    return m;
  }, [folders]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const isOpen = (id: string) => expanded.has(id) || trail.includes(id);
  const flip = (id: string) => setExpanded((s) => { const n = new Set(s); if (isOpen(id)) n.delete(id); else n.add(id); return n; });
  const top = `${space.id}.`;
  const rows = (parent: string, depth: number): preact.JSX.Element[] =>
    (byParent.get(parent) ?? []).flatMap((f) => {
      const kids = byParent.has(f.id);
      return [
        <li key={f.id} style={{ paddingLeft: `${Math.min(depth, 8) * 14}px` }}>
          <button type="button" class="tree__arrow" aria-label={isOpen(f.id) ? `Close ${f.name}` : `Open ${f.name}`} disabled={!kids} onClick={() => flip(f.id)}>
            {kids ? (isOpen(f.id) ? '▾' : '▸') : ''}
          </button>
          <a href="#" class={`folder${current === f.id ? ' is-active' : ''}`} onClick={(e) => { e.preventDefault(); navigate(folderHref(f.id)); }}>
            <span class="folder__name"><Ic name="folder" /> {f.name}</span>
          </a>
        </li>,
        ...(isOpen(f.id) ? rows(f.id, depth + 1) : []),
      ];
    });
  return (
    <section class="tree">
      <div class="tree__top">
        <button type="button" class="tree__arrow" aria-label={open ? `Close ${space.name}` : `Open ${space.name}`} onClick={() => setOpen(!open)}>{open ? '▾' : '▸'}</button>
        <a href="#" class={`folder${current === top ? ' is-active' : ''}`} onClick={(e) => { e.preventDefault(); setOpen(true); navigate(folderHref(top)); }}>
          <span class="folder__name"><Ic name={space.kind === 'mine' ? 'folders' : space.kind === 'team' ? 'users' : 'link'} /> {space.name}</span>
        </a>
      </div>
      {open && <ul class="tree__list">{rows(top, 1)}</ul>}
    </section>
  );
}

function Storage({ used, limit }: { used: number; limit: number }) {
  const share = limit ? Math.min(1, used / limit) : 0;
  return (
    <div class={`storage${share > 0.9 ? ' is-full' : ''}`}>
      <span class="storage__bar"><i style={{ width: `${Math.max(1, Math.round(share * 100))}%` }} /></span>
      <span class="muted small">{sizeText(used)} of {sizeText(limit)} used, mail and files together</span>
    </div>
  );
}

// ---------------------------------------------------------------------------- pop-ups

function NameBox({ title, label, initial, save, onClose }: { title: string; label: string; initial: string; save: (name: string) => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState(initial);
  const [busy, error, run] = useAction();
  return (
    <Modal title={title} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await save(name.trim()); onClose(); }); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>{label}</span><input value={name} autoFocus required maxLength={255} onInput={(e) => setName(e.currentTarget.value)} /></label>
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Save</Button><Button onClick={onClose}>Cancel</Button></div>
      </form>
    </Modal>
  );
}

const PREVIEW = ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'application/pdf', 'text/plain', 'text/csv'];

function FileBox({ node, writable, onClose, onChanged, onMove, onShare, canEmail }: {
  node: FileNode; writable: boolean; onClose: () => void; onChanged: () => void; onMove: () => void;
  onShare?: () => void; canEmail: boolean;
}) {
  const [renaming, setRenaming] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();
  const url = filesUrl(`/files/download/${encodeURIComponent(node.id)}`);
  const type = (node.type ?? '').split(';')[0]!;
  const show = PREVIEW.includes(type);
  if (renaming) {
    return <NameBox title={`Rename ${node.name}`} label="Name" initial={node.name} onClose={() => { setRenaming(false); onClose(); }}
                    save={async (name) => { await api(`/files/nodes/${encodeURIComponent(node.id)}`, 'PATCH', { name }); onChanged(); }} />;
  }
  return (
    <Modal title={node.name} intro={`${sizeText(node.size)} · changed ${when(node.modified)}`} onClose={onClose}>
      <div class="ui-modal__body file-box">
        {error && <Notice tone="error">{error}</Notice>}
        {show ? (
          type.startsWith('image/')
            ? <img class="file-box__picture" src={`${url}?show=1`} alt={node.name} />
            : type === 'application/pdf'
              ? <iframe class="file-box__frame" title={node.name} src={`${url}?show=1`} />
              : <iframe class="file-box__frame" title={node.name} src={`${url}?show=1`} sandbox="" />
        ) : <p class="file-box__none"><span aria-hidden="true">{icon(node)}</span> There's no preview for this kind of file. Download it to open it.</p>}
        {asking && <Notice tone="warning">Delete {node.name}? There's no bin: it's gone for good.</Notice>}
      </div>
      <div class="ui-modal__foot">
        <a class="btn btn--primary" href={url} download={node.name}>Download</a>
        {onShare && <Button onClick={onShare}>Share…</Button>}
        {canEmail && <Button onClick={() => emailFiles([node.id])}>Email it</Button>}
        {writable && node.can_change && <Button onClick={() => setRenaming(true)}>Rename</Button>}
        {writable && node.can_change && <Button onClick={onMove}>Move…</Button>}
        {writable && node.can_change && (asking
          ? <Button variant="danger" busy={busy} onClick={() => void run(async () => { await api('/files/delete', 'POST', { ids: [node.id] }); onChanged(); onClose(); })}>Yes, delete it</Button>
          : <Button variant="danger" onClick={() => setAsking(true)}>Delete…</Button>)}
      </div>
    </Modal>
  );
}

function MoveBox({ space, ids, onClose }: { space: Space; ids: string[]; onClose: (moved: boolean) => void }) {
  const [tree] = useLoad(() => api<{ data: FolderRef[] }>(`/files/tree/${encodeURIComponent(space.id)}`), [space.id]);
  const [to, setTo] = useState(`${space.id}.`);
  const [busy, error, run] = useAction();
  const folders = tree.state === 'ready' ? tree.data.data : [];
  const byParent = new Map<string, FolderRef[]>();
  folders.forEach((f) => byParent.set(f.parent, [...(byParent.get(f.parent) ?? []), f]));
  const options: Array<[string, string]> = [[`${space.id}.`, space.name]];
  const walk = (parent: string, depth: number) => (byParent.get(parent) ?? []).forEach((f) => {
    if (ids.includes(f.id)) return; // not into itself
    options.push([f.id, `${'   '.repeat(depth)}${f.name}`]);
    walk(f.id, depth + 1);
  });
  walk(`${space.id}.`, 1);
  return (
    <Modal title={ids.length === 1 ? 'Move to' : `Move ${ids.length} to`} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api('/files/move', 'POST', { ids, to }); onClose(true); }); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>Folder</span>
            <select value={to} onChange={(e) => setTo(e.currentTarget.value)} size={Math.min(10, Math.max(4, options.length))}>
              {options.map(([id, name]) => <option key={id} value={id} style={{ whiteSpace: 'pre' }}>{name}</option>)}
            </select>
          </label>
        </div>
        <div class="ui-modal__foot"><Button variant="primary" type="submit" busy={busy}>Move here</Button><Button onClick={() => onClose(false)}>Cancel</Button></div>
      </form>
    </Modal>
  );
}
