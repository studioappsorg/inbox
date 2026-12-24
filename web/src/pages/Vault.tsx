/**
 * My Vault: the person's own passwords (Vault-Design.md §4, in the passwords repo). Only theirs:
 * owners have no settings for it and no way in, and nobody can recover it for them.
 *
 * Names, websites and usernames show straight away; passwords, PINs and other secrets are locked
 * with the person's passphrase, in this browser (vault/core.ts), and need it to be seen or copied.
 * Unlocked, it locks again after 15 minutes without use, or when the tab closes.
 *
 * The address: /vault (everything), /vault/<kind> (logins, bank accounts, cards, notes, Wi-Fi).
 */

import { Button, Checkbox, EmptyState, Field, Modal, Notice, TextArea, type PanelContent } from '@studioapps/ui';
import { useEffect, useMemo, useState } from 'preact/hooks';
import { api, ApiError } from '../api';
import { Link } from '../router';
import { describe, useLoad } from '../ui';
import {
  CantOpen, generatePassword, newItemId, newVault, strength, tidyRecoveryCode, unlock, unlockWithRecoveryCode,
  type LockedKeys, type Unlocked,
} from '../vault/core';
import { FIELDS, KINDS, download, fromCsv, kindName, subtitle, toCsv, type Kind, type Opened, type Stored } from '../vault/items';
import { copySecret, current, lock, onChange, setUnlocked } from '../vault/session';
import { Screen } from './Shell';

interface Status { set_up: boolean; keys: LockedKeys | null }

const ONLY_YOU = 'Only you can open My Vault. Nobody else, not even an owner, can see what\u2019s in it or get it back for you.';

export function VaultScreen({ path }: { path: string }) {
  const [status, reload] = useLoad(() => api<Status>('/me/vault'), []);
  const left: PanelContent = { title: 'My Vault', body: <Kinds path={path} /> };
  if (status.state === 'loading') return <Screen path={path} left={left}><p class="muted">Loading…</p></Screen>;
  if (status.state === 'error') return <Screen path={path} left={left}><Notice tone="error">{status.error}</Notice></Screen>;
  const { keys } = status.data;
  return (
    <Screen path={path} left={left} status={keys ? <LockState /> : 'Not set up yet'}>
      {keys ? <VaultHome path={path} initialKeys={keys} onGone={reload} /> : <SetUp onDone={reload} />}
    </Screen>
  );
}

/** For the status bar: locked, or open until 15 minutes without use. */
function LockState() {
  const [, redraw] = useState(0);
  useEffect(() => onChange(() => redraw((n) => n + 1)), []);
  return <>{current() ? 'My Vault is open: it locks after 15 minutes without use' : 'My Vault is locked'}</>;
}

function Kinds({ path }: { path: string }) {
  const on = path.split('/')[2] ?? '';
  return (
    <nav class="folders">
      <ul class="folders__box vault-kinds">
        <li><Link href="/vault" class={`folder${on === '' ? ' is-active' : ''}`}>Everything</Link></li>
        {KINDS.map((k) => (
          <li key={k.kind}><Link href={`/vault/${k.kind}`} class={`folder${on === k.kind ? ' is-active' : ''}`}>{k.many}</Link></li>
        ))}
      </ul>
    </nav>
  );
}

// ---------------------------------------------------------------------------- setting up

function SetUp({ onDone }: { onDone: () => void }) {
  const [passphrase, setPassphrase] = useState('');
  const [again, setAgain] = useState('');
  const [made, setMade] = useState<{ keys: LockedKeys; code: string; vault: Unlocked } | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rating = strength(passphrase);
  const ok = passphrase.length >= 12 && rating.score >= 2 && passphrase === again;

  const make = async () => {
    setBusy(true); setError(null);
    try {
      const { keys, recoveryCode, vault } = await newVault(passphrase);
      setMade({ keys, code: recoveryCode, vault });
    } catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };
  const finish = async () => {
    if (!made) return;
    setBusy(true); setError(null);
    try {
      await api('/me/vault/keys', 'PUT', made.keys);
      setUnlocked(made.vault);
      setPassphrase(''); setAgain('');
      onDone();
    } catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };

  if (made) {
    return (
      <div class="vault-setup">
        <h1>Your recovery code</h1>
        <p>If you ever forget your passphrase, this code is the only way back into My Vault. Keep it somewhere safe,
          away from this computer: printed, or in another password manager.</p>
        <p class="vault-code" aria-label="Recovery code">{made.code}</p>
        <div class="row">
          <Button onClick={() => void copySecret(made.code)}>Copy</Button>
          <Button onClick={() => download('my-vault-recovery-code.txt', `My Vault recovery code\r\n\r\n${made.code}\r\n`, 'text/plain')}>Download</Button>
        </div>
        <Checkbox label="I've saved my recovery code somewhere safe" checked={saved} onChecked={setSaved} />
        {error && <Notice tone="error">{error}</Notice>}
        <div class="row"><Button variant="primary" disabled={!saved} busy={busy} onClick={() => void finish()}>Open My Vault</Button></div>
      </div>
    );
  }
  return (
    <form class="vault-setup" onSubmit={(e) => { e.preventDefault(); if (ok) void make(); }}>
      <h1>Set up My Vault</h1>
      <p>Keep your passwords, PINs, cards and other private details in one place. {ONLY_YOU}</p>
      <p>Choose a <b>passphrase</b> for it: a few words only you would put together, different from your sign-in password.
        You'll enter it to see or copy a password.</p>
      <div class="form-grid">
        <Field label="Passphrase" type="password" value={passphrase} onValue={setPassphrase} autoComplete="new-password"
               hint={passphrase ? `${rating.label}${passphrase.length < 12 ? ': use at least 12 characters' : ''}` : 'At least 12 characters'} />
        <Field label="The same again" type="password" value={again} onValue={setAgain} autoComplete="new-password"
               error={again && again !== passphrase ? "That isn't the same" : null} />
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <div class="row"><Button type="submit" variant="primary" disabled={!ok} busy={busy}>Next</Button></div>
    </form>
  );
}

// ---------------------------------------------------------------------------- unlocking

type Asking = { resolve: (vault: Unlocked | null) => void } | null;

function UnlockBox({ keys, onKeys, onDone, onGone }: {
  keys: LockedKeys; onKeys: (keys: LockedKeys) => void; onDone: (vault: Unlocked | null) => void; onGone: () => void;
}) {
  const [mode, setMode] = useState<'passphrase' | 'recovery' | 'new' | 'start-again'>('passphrase');
  const [text, setText] = useState('');
  const [again, setAgain] = useState('');
  const [recovered, setRecovered] = useState<Unlocked | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const go = (m: typeof mode) => { setMode(m); setText(''); setAgain(''); setError(null); };

  const submit = async () => {
    setBusy(true); setError(null);
    try {
      if (mode === 'passphrase') {
        onDone(await unlock(text, keys));
      } else if (mode === 'recovery') {
        if (!tidyRecoveryCode(text)) { setError('A recovery code is 25 letters and numbers, in five groups.'); return; }
        setRecovered(await unlockWithRecoveryCode(text, keys));
        go('new');
      } else if (mode === 'new' && recovered) {
        const changed = await recovered.relock(text, keys);
        await api('/me/vault/keys', 'PUT', changed);
        onKeys(changed);
        onDone(recovered);
      } else if (mode === 'start-again') {
        await api('/me/vault/start-again', 'POST', { confirm: text.trim().toLowerCase() });
        lock();
        onGone();
      }
    } catch (e) {
      setError(e instanceof CantOpen
        ? mode === 'recovery' ? "That isn't your recovery code." : "That isn't your My Vault passphrase."
        : describe(e));
    } finally { setBusy(false); }
  };

  const titles = { passphrase: 'Unlock My Vault', recovery: 'Use your recovery code', new: 'Choose a new passphrase', 'start-again': 'Start again' };
  const newOk = text.length >= 12 && strength(text).score >= 2 && text === again;
  return (
    <Modal title={titles[mode]} onClose={() => onDone(null)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div class="ui-modal__body">
          {mode === 'passphrase' && <>
            <Field label="Your My Vault passphrase" type="password" value={text} onValue={setText} autoComplete="off" />
            <p class="muted small">It locks again after 15 minutes without use.</p>
          </>}
          {mode === 'recovery' && <Field label="Recovery code" value={text} onValue={setText} autoComplete="off" placeholder="XXXXX-XXXXX-XXXXX-XXXXX-XXXXX" />}
          {mode === 'new' && <>
            <p>Your recovery code worked. Choose a new passphrase; your recovery code stays the same.</p>
            <Field label="New passphrase" type="password" value={text} onValue={setText} autoComplete="new-password" hint={strength(text).label} />
            <Field label="The same again" type="password" value={again} onValue={setAgain} autoComplete="new-password" />
          </>}
          {mode === 'start-again' && <>
            <Notice tone="warning">Without your passphrase or recovery code, what's in My Vault can't be opened by anyone.
              Starting again deletes it all, for good, and sets up a new, empty vault.</Notice>
            <Field label='Type "delete my vault" to confirm' value={text} onValue={setText} autoComplete="off" />
          </>}
          {error && <Notice tone="error">{error}</Notice>}
          {mode === 'passphrase' && <p class="small"><button type="button" class="link-button" onClick={() => go('recovery')}>Forgot your passphrase?</button></p>}
          {mode === 'recovery' && <p class="small"><button type="button" class="link-button" onClick={() => go('start-again')}>Lost your recovery code too?</button></p>}
        </div>
        <div class="ui-modal__foot">
          <Button onClick={() => onDone(null)}>Cancel</Button>
          <Button type="submit" variant={mode === 'start-again' ? 'danger' : 'primary'} busy={busy}
                  disabled={mode === 'new' ? !newOk : mode === 'start-again' ? text.trim().toLowerCase() !== 'delete my vault' : !text}>
            {mode === 'start-again' ? 'Delete everything and start again' : mode === 'new' ? 'Save and unlock' : 'Unlock'}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------- the vault

const closeMenu = (e: Event) => { (e.currentTarget as HTMLElement).closest('details')?.removeAttribute('open'); };

function VaultHome({ path, initialKeys, onGone }: { path: string; initialKeys: LockedKeys; onGone: () => void }) {
  const kind = (path.split('/')[2] ?? '') as Kind | '';
  const [keys, setKeys] = useState(initialKeys);
  const [list, reload] = useLoad(() => api<{ data: Stored[] }>('/me/vault/items'), []);
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState<Stored | null>(null);
  const [adding, setAdding] = useState<Kind | null>(null);
  const [tool, setTool] = useState<'import' | 'export' | 'passphrase' | null>(null);
  const [asking, setAsking] = useState<Asking>(null);
  const [, redraw] = useState(0);
  useEffect(() => onChange(() => redraw((n) => n + 1)), []);

  /** The unlocked vault, asking for the passphrase if it's locked; null if the person cancels. */
  const unlocked = (): Promise<Unlocked | null> => {
    const have = current();
    if (have) return Promise.resolve(have);
    return new Promise((resolve) => setAsking({ resolve }));
  };

  const items = list.state === 'ready' ? list.data.data : [];
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((i) => (!kind || i.kind === kind)
      && (!q || [i.name, i.data.url, i.data.username, i.data.bank, i.data.network].some((v) => v?.toLowerCase().includes(q))));
  }, [items, kind, search]);
  const isLocked = !current();

  return (
    <div class="vault">
      <div class="vault__head">
        <h1>{kind ? KINDS.find((k) => k.kind === kind)?.many : 'My Vault'}</h1>
        <div class="row">
          <Button variant="primary" onClick={() => setAdding(kind || 'login')}>Add</Button>
          <details class="vault__more">
            <summary class="btn btn--plain">More</summary>
            <div class="vault__menu">
              <button type="button" onClick={(e) => { closeMenu(e); setTool('import'); }}>Import passwords…</button>
              <button type="button" onClick={(e) => { closeMenu(e); setTool('export'); }}>Export…</button>
              <button type="button" onClick={(e) => { closeMenu(e); setTool('passphrase'); }}>Change passphrase…</button>
            </div>
          </details>
          {isLocked
            ? <Button onClick={() => void unlocked()}>Unlock</Button>
            : <Button onClick={lock}>Lock</Button>}
        </div>
      </div>
      <p class="muted small">{ONLY_YOU}</p>
      <input class="vault__search" type="search" placeholder="Search names, websites, usernames" value={search}
             onInput={(e) => setSearch(e.currentTarget.value)} aria-label="Search My Vault" />
      {list.state === 'loading' && <p class="muted">Loading…</p>}
      {list.state === 'error' && <Notice tone="error">{list.error}</Notice>}
      {list.state === 'ready' && !items.length && (
        <EmptyState title="Nothing here yet" action={<Button variant="primary" onClick={() => setAdding('login')}>Add your first login</Button>}>
          Add logins one at a time, or import them from your browser or another password manager (More › Import).
        </EmptyState>
      )}
      {list.state === 'ready' && items.length > 0 && !shown.length && <p class="muted">Nothing matches.</p>}
      <ul class="vault__list">
        {shown.map((item) => (
          <li key={item.id}>
            <button type="button" class="vault__row" onClick={() => setOpen(item)}>
              <span class={`vault__badge vault__badge--${item.kind}`} aria-hidden="true">{item.name.slice(0, 1).toUpperCase()}</span>
              <span class="vault__row-text"><strong>{item.name}</strong><span class="muted">{subtitle(item) || kindName(item.kind)}</span></span>
            </button>
          </li>
        ))}
      </ul>

      {(open || adding) && (
        <ItemBox key={open?.id ?? `new-${adding}`} item={open} kind={open?.kind ?? adding!} unlocked={unlocked}
                 onClose={() => { setOpen(null); setAdding(null); }}
                 onSaved={() => { setOpen(null); setAdding(null); reload(); }} />
      )}
      {tool === 'import' && <ImportBox unlocked={unlocked} onClose={() => setTool(null)} onDone={() => { setTool(null); reload(); }} />}
      {tool === 'export' && <ExportBox items={items} unlocked={unlocked} onClose={() => setTool(null)} />}
      {tool === 'passphrase' && <PassphraseBox keys={keys} unlocked={unlocked} onClose={() => setTool(null)} onKeys={setKeys} />}
      {asking && (
        <UnlockBox keys={keys} onKeys={setKeys} onGone={() => { setAsking(null); onGone(); }}
                   onDone={(vault) => { if (vault) setUnlocked(vault); asking.resolve(vault); setAsking(null); }} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------- one item

function ItemBox({ item, kind: startKind, unlocked, onClose, onSaved }: {
  item: Stored | null; kind: Kind; unlocked: () => Promise<Unlocked | null>; onClose: () => void; onSaved: () => void;
}) {
  const [kind, setKind] = useState<Kind>(startKind);
  const [editing, setEditing] = useState(item === null);
  const [secrets, setSecrets] = useState<Record<string, string> | null>(item ? null : {});
  const [form, setForm] = useState<Record<string, string>>(() => ({ name: item?.name ?? '', ...(item?.data ?? {}) }));
  const [notesHidden, setNotesHidden] = useState(item?.data.notes_hidden === '1');
  const [revealed, setRevealed] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fields = FIELDS[kind];

  /** The item's secrets, unlocking first if need be; null if the person cancelled. */
  const openSecrets = async (): Promise<Record<string, string> | null> => {
    if (secrets) return secrets;
    if (!item) return {};
    const vault = await unlocked();
    if (!vault) return null;
    try {
      const found = item.secrets ? await vault.openSecrets(item.id, item.secrets) : {};
      setSecrets(found);
      return found;
    } catch (e) {
      setError(e instanceof CantOpen ? "This item's secrets couldn't be opened." : describe(e));
      return null;
    }
  };

  const startEditing = async () => {
    const found = await openSecrets();
    if (!found) return;
    setForm((f) => ({ ...f, ...found }));
    setEditing(true);
  };

  const save = async () => {
    setBusy(true); setError(null);
    try {
      const vault = await unlocked();
      if (!vault) return;
      const id = item?.id ?? newItemId();
      const data: Record<string, string> = {};
      const secret: Record<string, string> = {};
      for (const f of fields) {
        const v = (form[f.key] ?? '').trim();
        if (!v) continue;
        if (f.secret) secret[f.key] = v; else data[f.key] = v;
      }
      const notes = (form.notes ?? '').trim();
      if (notes && notesHidden) { secret.notes = notes; data.notes_hidden = '1'; } else if (notes) data.notes = notes;
      if (kind === 'card' && secret.number) data.last4 = secret.number.replace(/\D/g, '').slice(-4);
      const name = (form.name ?? '').trim() || (kind === 'login' ? data.url ?? '' : '') || kindName(kind);
      const sealed = Object.keys(secret).length ? await vault.lockSecrets(id, secret) : '';
      await api('/me/vault/items', 'PUT', { items: { [id]: { kind, name: name.slice(0, 200), data, secrets: sealed } } });
      onSaved();
    } catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };

  const remove = async () => {
    if (!item) return;
    setBusy(true);
    try { await api(`/me/vault/items/${encodeURIComponent(item.id)}`, 'DELETE'); onSaved(); }
    catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };

  const reveal = async (key: string) => {
    if (!(await openSecrets())) return;
    setRevealed((r) => { const n = new Set(r); if (n.has(key)) n.delete(key); else n.add(key); return n; });
  };
  const copy = async (key: string, secret: boolean) => {
    const value = secret ? (await openSecrets())?.[key] : item?.data[key];
    if (value) await copySecret(value);
  };

  if (!editing && item) {
    const notesKey = item.data.notes_hidden === '1' ? 'notes' : null;
    const rows = [...fields, { key: 'notes', label: 'Notes', secret: !!notesKey, multiline: true }]
      .filter((f) => (f.secret ? true : item.data[f.key]));
    return (
      <Modal title={item.name} intro={kindName(item.kind)} onClose={onClose}>
        <div class="ui-modal__body vault-item">
          <dl>
            {rows.map((f) => {
              const value = f.secret ? secrets?.[f.key] : item.data[f.key];
              if (f.secret && secrets && !value) return null;
              const shown = f.secret ? (revealed.has(f.key) ? value : '••••••••••') : value;
              return (
                <div key={f.key} class="vault-item__row">
                  <dt>{f.label}</dt>
                  <dd class={f.multiline ? 'vault-item__multi' : ''}>
                    {f.key === 'url' && value ? <a href={value.includes('://') ? value : `https://${value}`} target="_blank" rel="noopener noreferrer">{value}</a> : shown}
                    <span class="vault-item__actions">
                      {f.secret && <button type="button" class="link-button" onClick={() => void reveal(f.key)}>{revealed.has(f.key) ? 'Hide' : 'Show'}</button>}
                      <button type="button" class="link-button" onClick={() => void copy(f.key, !!f.secret)}>Copy</button>
                    </span>
                  </dd>
                </div>
              );
            })}
          </dl>
          {error && <Notice tone="error">{error}</Notice>}
          {confirmDelete && <Notice tone="warning">Delete “{item.name}” for good?</Notice>}
        </div>
        <div class="ui-modal__foot">
          {confirmDelete
            ? <><Button onClick={() => setConfirmDelete(false)}>Keep it</Button><Button variant="danger" busy={busy} onClick={() => void remove()}>Delete</Button></>
            : <><Button variant="danger" onClick={() => setConfirmDelete(true)}>Delete</Button><Button onClick={onClose}>Close</Button>
               <Button variant="primary" onClick={() => void startEditing()}>Edit</Button></>}
        </div>
      </Modal>
    );
  }

  const set = (key: string) => (v: string) => setForm((f) => ({ ...f, [key]: v }));
  return (
    <Modal title={item ? `Edit ${item.name}` : `New ${kindName(kind).toLowerCase()}`} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div class="ui-modal__body vault-form">
          {!item && (
            <div class="vault-kind-pick" role="radiogroup" aria-label="Kind">
              {KINDS.map((k) => (
                <button key={k.kind} type="button" role="radio" aria-checked={kind === k.kind}
                        class={`chip${kind === k.kind ? ' is-on' : ''}`} onClick={() => setKind(k.kind)}>{k.one}</button>
              ))}
            </div>
          )}
          <Field label="Name" value={form.name ?? ''} onValue={set('name')} required={kind !== 'login'} placeholder={kind === 'login' ? 'e.g. Supplier portal' : ''} />
          {fields.map((f) => f.multiline
            ? <TextArea key={f.key} label={f.label} value={form[f.key] ?? ''} onValue={set(f.key)} rows={6} />
            : (
              <div key={f.key} class="vault-form__field">
                <Field label={f.label} type={f.secret && !revealed.has(f.key) ? 'password' : f.type === 'url' ? 'url' : 'text'}
                       value={form[f.key] ?? ''} onValue={set(f.key)} autoComplete="off" />
                {f.secret && <button type="button" class="link-button" onClick={() => setRevealed((r) => { const n = new Set(r); if (n.has(f.key)) n.delete(f.key); else n.add(f.key); return n; })}>
                  {revealed.has(f.key) ? 'Hide' : 'Show'}</button>}
                {f.generate && <button type="button" class="link-button" onClick={() => { set(f.key)(generatePassword()); setRevealed((r) => new Set(r).add(f.key)); }}>Make a strong one</button>}
                {f.generate && form[f.key] && <small class="muted">{strength(form[f.key]!).label}</small>}
              </div>
            ))}
          {kind !== 'note' && <>
            <TextArea label="Notes" value={form.notes ?? ''} onValue={set('notes')} rows={3} />
            <Checkbox label="Keep the notes locked with my passphrase" checked={notesHidden} onChecked={setNotesHidden} />
          </>}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy}>Save</Button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------- import, export, passphrase

function ImportBox({ unlocked, onClose, onDone }: { unlocked: () => Promise<Unlocked | null>; onClose: () => void; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<number | null>(null);
  const run = async () => {
    if (!file) return;
    setBusy(true); setError(null);
    try {
      const found = fromCsv(await file.text());
      if (!found.length) { setError("Nothing to import was found in that file. It should be a CSV export of passwords."); return; }
      const vault = await unlocked();
      if (!vault) return;
      for (let i = 0; i < found.length; i += 250) {
        const batch: Record<string, unknown> = {};
        for (const item of found.slice(i, i + 250)) {
          const id = newItemId();
          const secret = Object.fromEntries(Object.entries(item.secret).filter(([, v]) => v));
          const data = Object.fromEntries(Object.entries(item.data).filter(([, v]) => v));
          batch[id] = { kind: item.kind, name: item.name.slice(0, 200), data, secrets: Object.keys(secret).length ? await vault.lockSecrets(id, secret) : '' };
        }
        await api('/me/vault/items', 'PUT', { items: batch });
      }
      setDone(found.length);
    } catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="Import passwords" onClose={done === null ? onClose : onDone}>
      <div class="ui-modal__body">
        {done === null ? <>
          <p>Choose a <b>CSV</b> file of passwords exported from Chrome, Edge, Safari, Firefox, Bitwarden, 1Password or another
            password manager. They're locked here, in your browser, before they're saved.</p>
          <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.currentTarget.files?.[0] ?? null)} />
          <p class="muted small">Once they're in, delete the exported file: it isn't encrypted.</p>
        </> : <Notice tone="success">{done} {done === 1 ? 'item' : 'items'} imported. Now delete the file you imported from.</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
      </div>
      <div class="ui-modal__foot">
        {done === null
          ? <><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!file} onClick={() => void run()}>Import</Button></>
          : <Button variant="primary" onClick={onDone}>Done</Button>}
      </div>
    </Modal>
  );
}

export async function openAll(vault: Unlocked, items: Stored[]): Promise<Opened[]> {
  return Promise.all(items.map(async (item) => ({ ...item, plain: item.secrets ? await vault.openSecrets(item.id, item.secrets) : {} })));
}

function ExportBox({ items, unlocked, onClose }: { items: Stored[]; unlocked: () => Promise<Unlocked | null>; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setError(null);
    try {
      const vault = await unlocked();
      if (!vault) return;
      download(`my-vault-${new Date().toISOString().slice(0, 10)}.csv`, toCsv(await openAll(vault, items)));
      onClose();
    } catch (e) { setError(describe(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="Export My Vault" onClose={onClose}>
      <div class="ui-modal__body">
        <p>Everything in My Vault, opened here and saved as a CSV file that other password managers can import.</p>
        <Notice tone="warning">The file isn't encrypted: anyone who gets it can read your passwords. Import it, then delete it.</Notice>
        {error && <Notice tone="error">{error}</Notice>}
      </div>
      <div class="ui-modal__foot">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} disabled={!items.length} onClick={() => void run()}>Export {items.length} {items.length === 1 ? 'item' : 'items'}</Button>
      </div>
    </Modal>
  );
}

function PassphraseBox({ keys, unlocked, onClose, onKeys }: {
  keys: LockedKeys; unlocked: () => Promise<Unlocked | null>; onClose: () => void; onKeys: (keys: LockedKeys) => void;
}) {
  const [text, setText] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ok = text.length >= 12 && strength(text).score >= 2 && text === again;
  const run = async () => {
    setBusy(true); setError(null);
    try {
      const vault = await unlocked();
      if (!vault) return;
      const changed = await vault.relock(text, keys);
      await api('/me/vault/keys', 'PUT', changed);
      onKeys(changed);
      onClose();
    } catch (e) { setError(e instanceof ApiError ? e.message : describe(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="Change your passphrase" onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); if (ok) void run(); }}>
        <div class="ui-modal__body">
          <p>Your recovery code stays the same.</p>
          <Field label="New passphrase" type="password" value={text} onValue={setText} autoComplete="new-password" hint={text ? strength(text).label : 'At least 12 characters'} />
          <Field label="The same again" type="password" value={again} onValue={setAgain} autoComplete="new-password" />
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!ok}>Change passphrase</Button>
        </div>
      </form>
    </Modal>
  );
}

