/**
 * Choosing from Files without leaving what you're doing: a folder (Save to Files) or some files
 * (Attach from Files). A pop-up with the spaces down the side and one folder at a time.
 */

import { Ic } from '../icons';
import { Button, Modal, Notice } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type FileNode, type FilePage, type Space, type Spaces } from '../api';
import { describe, useLoad } from '../ui';

const fileSize = (n: number | null) => {
  if (n === null) return '';
  const k = 1024;
  if (n < k) return `${n} B`;
  if (n < k ** 2) return `${Math.round((n / k) * 10) / 10} KB`;
  return `${Math.round((n / k ** 2) * 10) / 10} MB`;
};

export function FilesPicker({ mode, title, action, busy, error, onPick, onClose }: {
  mode: 'folder' | 'files';
  title: string;
  /** The button's words, given what's chosen. */
  action: (chosen: FileNode[], folder: { id: string; name: string }) => string;
  busy?: boolean;
  error?: string | null;
  onPick: (folderId: string, chosen: FileNode[]) => void;
  onClose: () => void;
}) {
  const [spaces] = useLoad(() => api<Spaces>('/files/spaces'), []);
  const all: Space[] = spaces.state === 'ready'
    ? spaces.data.data.filter((s) => mode === 'files' || s.can_write)
    : [];
  const [folder, setFolder] = useState<string | null>(null);
  useEffect(() => { if (!folder && all[0]) setFolder(`${all[0].id}.`); }, [all.length]);
  const [page, setPage] = useState<FilePage | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [chosen, setChosen] = useState<Map<string, FileNode>>(new Map());
  useEffect(() => {
    if (!folder) return;
    let current = true;
    setProblem(null);
    api<FilePage>(`/files/list/${encodeURIComponent(folder)}?limit=200`)
      .then((p) => current && setPage(p))
      .catch((e) => current && setProblem(describe(e)));
    return () => { current = false; };
  }, [folder]);
  const space = folder ? all.find((s) => folder.startsWith(`${s.id}.`)) : undefined;
  const here = page?.path[page.path.length - 1] ?? { id: folder ?? '', name: space?.name ?? '' };
  const shown = (page?.data ?? []).filter((n) => mode === 'files' || n.folder);
  const flip = (n: FileNode) => setChosen((c) => { const m = new Map(c); if (m.has(n.id)) m.delete(n.id); else m.set(n.id, n); return m; });
  const picked = [...chosen.values()];
  const ready = mode === 'folder' ? Boolean(folder && space?.can_write) : picked.length > 0;
  return (
    <Modal title={title} onClose={onClose}>
      <div class="ui-modal__body picker">
        {(error || problem || spaces.state === 'error') && (
          <Notice tone="error">{error || problem || (spaces.state === 'error' ? spaces.error : '')}</Notice>
        )}
        <div class="picker__grid">
          <ul class="picker__spaces">
            {all.map((s) => (
              <li key={s.id}>
                <button type="button" class={folder?.startsWith(`${s.id}.`) ? 'is-active' : ''} onClick={() => setFolder(`${s.id}.`)}>
                  <Ic name={s.kind === 'mine' ? 'folders' : s.kind === 'team' ? 'users' : 'link'} /> {s.name}
                </button>
              </li>
            ))}
          </ul>
          <div class="picker__main">
            <nav class="picker__path">
              {space && <button type="button" class="link-button" onClick={() => setFolder(`${space.id}.`)}>{space.name}</button>}
              {page?.path.map((p) => (
                <span key={p.id}> › <button type="button" class="link-button" onClick={() => setFolder(p.id)}>{p.name}</button></span>
              ))}
            </nav>
            <ul class="picker__list">
              {shown.length === 0 && <li class="muted picker__empty">{mode === 'folder' ? 'No folders in here' : 'Nothing in here'}</li>}
              {shown.map((n) => (
                <li key={n.id}>
                  {n.folder ? (
                    <button type="button" class="picker__row" onClick={() => setFolder(n.id)}><Ic name="folder" /> {n.name}</button>
                  ) : (
                    <label class="picker__row">
                      <input type="checkbox" checked={chosen.has(n.id)} onChange={() => flip(n)} />
                      <span><Ic name="file" /> {n.name}</span> <span class="muted small">{fileSize(n.size)}</span>
                    </label>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
      <div class="ui-modal__foot">
        <Button variant="primary" busy={busy} disabled={!ready} onClick={() => folder && onPick(folder, picked)}>
          {action(picked, here)}
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </Modal>
  );
}
