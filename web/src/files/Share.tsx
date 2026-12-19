/**
 * Sharing a file or folder, as in Google Drive: people here, each able to view it (or, for a
 * folder, change it too), and General access: only them, or anyone with the link. Each change
 * is saved as it's made.
 */

import { Ic } from '../icons';
import { Button, Modal, Notice } from '@studioapps/ui';
import { useMemo, useRef, useState } from 'preact/hooks';
import { api, type FileNode } from '../api';
import { usePeople } from '../calendar/People';
import { useSession } from '../session';
import { useAction, useLoad } from '../ui';

type Level = 'see' | 'change';
interface Shared { node: FileNode; people: Record<string, Level>; link: string | null }

export function ShareBox({ id, name, onClose }: { id: string; name: string; onClose: (changed: boolean) => void }) {
  const { session } = useSession();
  const url = `/files/nodes/${encodeURIComponent(id)}`;
  const [loaded] = useLoad(() => api<Shared>(`${url}/sharing`), [id]);
  const [now, setNow] = useState<Shared | null>(null);
  const shared = now ?? (loaded.state === 'ready' ? loaded.data : null);
  const directory = usePeople().filter((p) => !p.team);
  const [typed, setTyped] = useState('');
  const [level, setLevel] = useState<Level>('see');
  const [copied, setCopied] = useState(false);
  const [busy, error, run, setError] = useAction();
  const changed = useRef(false);
  const linkBox = useRef<HTMLInputElement>(null);

  const folder = shared?.node.folder ?? false;
  const people = shared?.people ?? {};
  const byEmail = useMemo(() => new Map(directory.map((p) => [p.email.toLowerCase(), p])), [directory]);
  const choices = directory.filter((p) => !people[p.email.toLowerCase()]);

  const save = (next: Record<string, Level>) =>
    run(async () => {
      setNow(await api<Shared>(`${url}/sharing`, 'PUT', { people: next }));
      changed.current = true;
    });
  const add = () => {
    const words = typed.trim().toLowerCase();
    if (!words) return;
    const found = choices.find((p) => p.email.toLowerCase() === words || p.name.toLowerCase() === words
      || `${p.name} <${p.email}>`.toLowerCase() === words);
    if (!found) {
      setError(`${typed.trim()} doesn't have a mailbox here. You can share with people in the business, or turn on the link.`);
      return;
    }
    setTyped('');
    void save({ ...people, [found.email.toLowerCase()]: folder ? level : 'see' });
  };
  const setLink = (on: boolean) =>
    run(async () => {
      setNow(await api<Shared>(`${url}/link`, 'PUT', { on }));
      changed.current = true;
      setCopied(false);
    });
  const copy = async () => {
    if (!shared?.link) return;
    try {
      await navigator.clipboard.writeText(shared.link);
    } catch {
      linkBox.current?.select();
      document.execCommand('copy');
    }
    setCopied(true);
  };

  return (
    <Modal title={`Share “${name}”`} onClose={() => onClose(changed.current)}>
      <div class="ui-modal__body share">
        {loaded.state === 'error' && <Notice tone="error">{loaded.error}</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
        {shared && (
          <>
            <form class="share__add" onSubmit={(e) => { e.preventDefault(); add(); }}>
              <input list="share-people" value={typed} placeholder="Add people by name or email" aria-label="Add people"
                     onInput={(e) => { setTyped(e.currentTarget.value); setError(null); }} disabled={busy} />
              <datalist id="share-people">
                {choices.map((p) => <option key={p.email} value={`${p.name} <${p.email}>`} />)}
              </datalist>
              {folder && (
                <select value={level} aria-label="They can" onChange={(e) => setLevel(e.currentTarget.value as Level)}>
                  <option value="see">Viewer</option>
                  <option value="change">Editor</option>
                </select>
              )}
              <Button type="submit" busy={busy} disabled={!typed.trim()}>Share</Button>
            </form>

            <h3 class="share__title">People with access</h3>
            <ul class="share__people">
              <li>
                <span class="share__face" aria-hidden="true">{initial(session.user.name)}</span>
                <span class="share__who"><strong>{session.user.name} (you)</strong><span class="muted">{session.mailbox?.address}</span></span>
                <span class="muted share__role">Owner</span>
              </li>
              {Object.entries(people).map(([email, can]) => {
                const p = byEmail.get(email);
                return (
                  <li key={email}>
                    <span class="share__face" aria-hidden="true">{initial(p?.name ?? email)}</span>
                    <span class="share__who"><strong>{p?.name ?? email}</strong>{p && <span class="muted">{email}</span>}</span>
                    <select class="share__role" value={can} disabled={busy} aria-label={`${p?.name ?? email} can`}
                            onChange={(e) => {
                              const v = e.currentTarget.value;
                              const next = { ...people };
                              if (v === 'remove') delete next[email]; else next[email] = v as Level;
                              void save(next);
                            }}>
                      <option value="see">Viewer</option>
                      {folder && <option value="change">Editor</option>}
                      <option value="remove">Remove access</option>
                    </select>
                  </li>
                );
              })}
            </ul>
            <p class="muted small">
              {folder ? 'Viewers can see and download what’s in the folder. Editors can also add, change and delete things in it.'
                : 'People you share a file with can view and download it. To let people change things, share a folder.'}
            </p>

            <h3 class="share__title">General access</h3>
            <div class="share__access">
              <span class={`share__globe${shared.link ? ' is-on' : ''}`} aria-hidden="true"><Ic name={shared.link ? 'globe' : 'lock'} /></span>
              <div class="share__access-text">
                <select value={shared.link ? 'link' : 'restricted'} disabled={busy} aria-label="General access"
                        onChange={(e) => void setLink(e.currentTarget.value === 'link')}>
                  <option value="restricted">Restricted</option>
                  <option value="link">Anyone with the link</option>
                </select>
                <span class="muted small">
                  {shared.link ? 'Anyone on the internet with the link can view and download it, without signing in.'
                    : 'Only people with access can open it.'}
                </span>
              </div>
            </div>
            {shared.link && (
              <div class="share__link">
                <input ref={linkBox} readOnly value={shared.link} aria-label="The link" onFocus={(e) => e.currentTarget.select()} />
              </div>
            )}
          </>
        )}
      </div>
      <div class="ui-modal__foot">
        {shared?.link
          ? <Button onClick={() => void copy()}>{copied ? <><Ic name="check" /> Link copied</> : <><Ic name="link" /> Copy link</>}</Button>
          : <span />}
        <Button variant="primary" onClick={() => onClose(changed.current)}>Done</Button>
      </div>
    </Modal>
  );
}

function initial(name: string): string {
  return (name.trim()[0] ?? '?').toUpperCase();
}
