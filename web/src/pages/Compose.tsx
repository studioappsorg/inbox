/**
 * Writing a message, in a window docked over the list (windows.tsx): new, reply, reply all, forward, or a draft
 * opened again. Bold, italic, lists, links and pictures; attachments; the signature from My settings.
 * Drafts save themselves every 10 seconds while there's something new, when Inbox goes out of sight, and
 * when you close it, so nothing typed is lost.
 */

import { Ic } from '../icons';
import { Button, Notice } from '@studioapps/ui';
import { useEffect, useRef, useState } from 'preact/hooks';
import { api, ApiError, sizeText, who, type Contact, type DraftBody, type MessageDetail, type MyBox, type Prefs, type Uploaded } from '../api';
import { contactsOf } from './Contacts';
import { useSession } from '../session';
import { RichEditor } from '../editor';
import { give, partKept, partOf, Pictures, takeOut, type Part } from '../parts';
import { Unreachable } from '../reach';
import { addressesText, describe, parseAddresses, UserError } from '../ui';
import { FilesPicker } from '../files/Picker';
import { openSealed } from '../crypto/unlock';
import { MailWindow, type Place } from '../windows';

export interface ComposeStart {
  box: string;
  reply?: MessageDetail;
  mode?: 'reply' | 'all' | 'forward';
  draft?: string;
  /** Files to attach to start with (Email it, from Files). */
  files?: string[];
  /** Who it's to, to start with (Write, from Contacts). */
  to?: string;
}

function escape(text: string): string {
  return text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);
}

function quoted(m: MessageDetail): string {
  const said = `On ${new Date(m.received_at).toLocaleString()}, ${escape(who(m.from))} wrote:`;
  return `<p><br></p><p>${said}</p><blockquote>${m.html}</blockquote>`;
}

function forwarded(m: MessageDetail): string {
  return `<p><br></p><p>---------- Forwarded message ----------<br>From: ${escape(who(m.from))}<br>Date: ${escape(new Date(m.received_at).toLocaleString())}<br>Subject: ${escape(m.subject)}<br>To: ${escape(who(m.to))}</p>${m.html}`;
}

function prefix(subject: string, mark: string): string {
  return subject.toLowerCase().startsWith(mark.toLowerCase()) ? subject : `${mark} ${subject}`;
}

/** What the pop-up starts with, worked out before it shows, so it opens complete. */
interface Ready {
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  html: string;
  attachments: Part[];
  error: string | null;
  signatures: Signatures | null;
  /** The address it's From, when it isn't the mailbox's own: a draft's, or the one a reply was sent to. */
  fromAddress: string;
  /** A saved draft that couldn't be opened, and why. There's nothing to write in then: a blank message
   * in its place would be saved over it. */
  unopened?: string;
}

type Signatures = Pick<Prefs, 'signature' | 'signatures'>;

/** The signature for mail from this address: its own, or the usual one. */
const signatureFor = (s: Signatures | null, address: string): string => s?.signatures[address.toLowerCase()] ?? s?.signature ?? '';

/** Of the box's addresses, the first that `list` has (case ignored), or "". */
function oneOf(box: MyBox | undefined, list: Array<{ email: string }>): string {
  const mine = new Map((box?.addresses ?? [box?.address ?? '']).map((a) => [a.toLowerCase(), a]));
  for (const a of list) {
    const found = mine.get(a.email.toLowerCase());
    if (found) return found;
  }
  return '';
}

async function prepare(start: ComposeStart, boxes: MyBox[]): Promise<Ready> {
  const blank: Ready = { to: '', cc: '', bcc: '', subject: '', html: '<p><br></p>', attachments: [], error: null, signatures: null, fromAddress: '' };
  const box = boxes.find((b) => b.id === start.box);
  if (start.draft) {
    try {
      const d = await api<MessageDetail>(`/mail/${start.box}/messages/${start.draft}?keep_unread=1&remote=1`);
      const base = { ...blank, to: addressesText(d.to), cc: addressesText(d.cc), bcc: addressesText(d.bcc), subject: d.subject, fromAddress: oneOf(box, d.from) };
      if (!d.encrypted) {
        const own = await takeOut(start.box, start.draft, d.html, d.attachments);
        return { ...base, html: own.html, attachments: own.parts };
      }
      // Only I can read my mail: the draft is opened here, and its attachments put back.
      const opened = await openSealed(d.encrypted.url, true);
      if (!opened) return { ...base, unopened: 'Unlock your mail with your passphrase to open this draft.' };
      const attachments = opened.attachments.map((a) => partOf(new File([a.file], a.name, { type: a.type })));
      return { ...base, html: opened.html, attachments };
    } catch (e) {
      return { ...blank, unopened: describe(e) };
    }
  }
  blank.signatures = await api<Prefs>('/me/prefs').catch(() => null);
  const m = start.reply;
  // A reply or forward is From the address the message came to, when that's one of this mailbox's.
  const fromAddress = m ? oneOf(box, [...m.to, ...m.cc]) : '';
  const signed = `<p><br></p><div class="signature">${signatureFor(blank.signatures, fromAddress || box?.address || '')}</div>`;
  if (start.files?.length) {
    try {
      const got = await api<{ data: Uploaded[] }>(`/mail/${start.box}/attachments/from-files`, 'POST', { ids: start.files });
      const names = got.data.map((f) => f.name);
      return { ...blank, subject: names.length === 1 ? names[0]! : `${names.length} files`, html: `<p><br></p>${signed}`, attachments: got.data.map(partKept) };
    } catch (e) {
      return { ...blank, html: `<p><br></p>${signed}`, error: describe(e) };
    }
  }
  if (!m) return { ...blank, to: start.to ?? '', html: `<p><br></p>${signed}` };
  if (start.mode === 'forward') return { ...blank, fromAddress, subject: prefix(m.subject, 'Fwd:'), html: `<p><br></p>${signed}${forwarded(m)}` };
  const mine = new Set((box?.addresses ?? [box?.address ?? '']).map((a) => a.toLowerCase()));
  const replyTo = m.reply_to.length ? m.reply_to : m.from;
  const others = start.mode === 'all'
    ? [...m.to, ...m.cc].filter((a) => !mine.has(a.email.toLowerCase()) && !replyTo.some((r) => r.email === a.email))
    : [];
  return { ...blank, fromAddress, to: addressesText(replyTo), cc: addressesText(others), subject: prefix(m.subject, 'Re:'), html: `<p><br></p>${signed}${quoted(m)}` };
}

interface Docked { place: Place; onFront: () => void }

/** Gets everything ready first, then opens the window in one go: no empty box filling in. */
export function Compose({ start, boxes, onClose, onDraft, place, onFront }: {
  start: ComposeStart; boxes: MyBox[]; onClose: (sent: boolean) => void; onDraft: (id: string) => void;
} & Docked) {
  const [ready, setReady] = useState<Ready | null>(null);
  const [tries, setTries] = useState(0);
  const [trying, setTrying] = useState(false);
  useEffect(() => {
    let current = true;
    void prepare(start, boxes).then((r) => { if (current) { setReady(r); setTrying(false); } });
    return () => { current = false; };
  }, [tries]);
  if (!ready && start.draft) {
    // Its files may take a moment: show that the press was noticed.
    return (
      <MailWindow title="Draft" place={place} onFront={onFront} onClose={() => onClose(false)}>
        <div class="ui-modal__body"><p class="muted" role="status">Opening…</p></div>
      </MailWindow>
    );
  }
  if (ready?.unopened) {
    return (
      <MailWindow title={ready.subject || 'Draft'} place={place} onFront={onFront} onClose={() => onClose(false)}>
        <div class="ui-modal__body">
          <Notice tone="error">This draft couldn't be opened. {ready.unopened}</Notice>
          <p class="muted">It's still saved, just as you left it.</p>
          <div class="actions">
            <Button variant="primary" busy={trying} onClick={() => { setTrying(true); setTries(tries + 1); }}>Try again</Button>{' '}
            <Button onClick={() => onClose(false)}>Close</Button>
          </div>
        </div>
      </MailWindow>
    );
  }
  return ready ? <Composer start={start} boxes={boxes} ready={ready} onClose={onClose} onDraft={onDraft} place={place} onFront={onFront} /> : null;
}

const AUTOSAVE_MS = 10_000;
/** Waits before asking again whether a message went. */
const SEND_AGAIN_MS = [1000, 3000, 6000, 10_000];

const newSaveId = (): string => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');

function Composer({ start, boxes, ready, onClose, onDraft, place, onFront }: {
  start: ComposeStart; boxes: MyBox[]; ready: Ready; onClose: (sent: boolean) => void; onDraft: (id: string) => void;
} & Docked) {
  const { session } = useSession();
  const [from, setFrom] = useState(start.box);
  const [fromAddress, setFromAddress] = useState(ready.fromAddress);
  const [to, setTo] = useState(ready.to);
  const [cc, setCc] = useState(ready.cc);
  const [bcc, setBcc] = useState(ready.bcc);
  const [showCc, setShowCc] = useState(Boolean(ready.cc || ready.bcc));
  const [subject, setSubject] = useState(ready.subject);
  const [files, setFiles] = useState<Part[]>(ready.attachments);
  const [fromFiles, setFromFiles] = useState(false);
  const [picking, setPicking] = useState<string | null>(null);
  // The draft as last saved, and the mailbox it's in (From can move the message to another).
  const draft = useRef<{ id: string; box: string } | null>(start.draft ? { id: start.draft, box: start.box } : null);
  /** This message's own name, until it's sent: each save takes the place of the last by it. */
  const writing = useRef({ id: newSaveId(), saves: 0 });
  const pictures = useRef(new Pictures());
  const savedAt = useRef(0);
  const saving = useRef<Promise<boolean> | null>(null);
  /** Being sent or discarded: no more saving. */
  const finished = useRef(false);
  /** Once sending has been tried: its name, and what it said. */
  const sending = useRef<{ id: string; words: string } | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [kept, setKept] = useState<{ at: Date } | { problem: string } | null>(null);
  const [error, setError] = useState<string | null>(ready.error);
  const [busy, setBusy] = useState<'' | 'send' | 'save' | 'upload'>('');
  const editor = useRef<HTMLDivElement>(null);
  const changed = useRef(!start.draft && Boolean(ready.attachments.length));

  // Another From address: its signature takes the place of the one there, unless that's been changed.
  const signed = useRef<string | null>(null);
  const ourSignature = () => editor.current?.querySelector<HTMLElement>(':scope > .signature') ?? null;
  useEffect(() => { if (ready.signatures) signed.current = ourSignature()?.innerHTML ?? null; }, []);
  const signAs = (address: string) => {
    const there = ourSignature();
    if (!there || signed.current === null || there.innerHTML !== signed.current) return;
    there.innerHTML = signatureFor(ready.signatures, address);
    signed.current = there.innerHTML;
  };

  /** The message as it is now. `quiet`: leave out an address that's only half typed, rather than say so. */
  const body = (quiet = false): DraftBody | null => {
    const lists = [parseAddresses(to), parseAddresses(cc), parseAddresses(bcc)];
    const bad = lists.flatMap((l) => l.bad);
    if (bad.length && !quiet) {
      setError(`These don't look like email addresses: ${bad.join(', ')}`);
      return null;
    }
    return {
      to: lists[0]!.list, cc: lists[1]!.list, bcc: lists[2]!.list, subject,
      html: editor.current?.innerHTML ?? '',
      attachments: files.map((f) => ({ blob_id: f.blob_id, name: f.name, type: f.type })),
      in_reply_to: start.reply && start.mode !== 'forward' ? start.reply.id : null,
      forward_of: start.reply && start.mode === 'forward' ? start.reply.id : null,
      draft_id: draft.current?.box === from ? draft.current.id : null,
      writing_id: writing.current.id,
      save_number: ++writing.current.saves,
      from_address: fromAddress || null,
    };
  };

  /** With its pictures and files on the server, ready to save or send. */
  const complete = async (b: DraftBody, box: string): Promise<DraftBody> => {
    const html = await pictures.current.lighten(box, b.html);
    const attachments = [];
    for (const f of files) {
      const { blob_id, name, type } = await give(box, f);
      attachments.push({ blob_id, name, type });
    }
    return { ...b, html, attachments };
  };

  /** From was changed to another mailbox after a draft was saved: the one left in the first goes. */
  const tidy = (old: { id: string; box: string } | null) => {
    if (old && old.box !== from) void api(`/mail/${old.box}/messages/change`, 'POST', { ids: [old.id], trash: true }).catch(() => undefined);
  };

  /** What the message says, to tell whether it's been changed since. */
  const words = (b: DraftBody) => JSON.stringify([b.to, b.cc, b.bcc, b.subject, b.html, b.attachments.map((a) => a.name)]);

  /** It had gone already, though its answer never came. False: it's been changed since, so what's here
   * is kept, as a new message. */
  const wentBefore = (now: string): boolean => {
    const same = sending.current?.words === now;
    sending.current = null;
    draft.current = null;
    writing.current = { id: newSaveId(), saves: 0 };
    if (same) return true;
    changed.current = true;
    setKept(null);
    setError('This was already sent, without your latest changes. Sending now sends a second email.');
    return false;
  };

  const send = async () => {
    const b = body();
    if (!b) return;
    if (!b.to.length && !b.cc.length && !b.bcc.length) return setError('Who is it to? Add at least one address.');
    setBusy('send');
    setError(null);
    finished.current = true;
    try {
      await saving.current;
      const said = body()!;
      const now = words(said);
      const whole = await complete(said, from);
      for (let n = 0; ; n++) {
        const tried = sending.current;
        const send_id: string = tried?.id ?? newSaveId();
        sending.current = tried ?? { id: send_id, words: now };
        try {
          const done = await api<{ before: boolean }>(`/mail/${from}/send`, 'POST', { ...whole, send_id, send_again: tried !== null });
          if (done.before && !wentBefore(now)) { finished.current = false; return; }
          break;
        } catch (e) {
          // An answer that says no: it wasn't sent. Anything else may have been, so it's asked again.
          if (e instanceof ApiError && e.status < 500 && !tried) sending.current = null;
          if (!(e instanceof Unreachable)) throw e;
          const wait = SEND_AGAIN_MS[n];
          if (wait === undefined) throw new UserError("Couldn't reach Inbox to check this was sent. Press Send to try again: it won't be sent twice.");
          setWaiting(true);
          await new Promise((next) => setTimeout(next, wait));
        }
      }
      changed.current = false;
      tidy(draft.current);
      onClose(true);
    } catch (e) {
      finished.current = false;
      setError(describe(e));
    } finally {
      setWaiting(false);
      setBusy('');
    }
  };

  /** Save it as a draft. One at a time, so each replaces the one before. False: it couldn't be. */
  const keep = async (quiet: boolean): Promise<boolean> => {
    while (saving.current) await saving.current;
    if (finished.current) return true;
    const b = body(quiet);
    if (!b) return false;
    const box = from;
    changed.current = false; // what's typed from here on is for the next save
    const work = (async () => {
      try {
        const tried = sending.current;
        const saved = await api<{ id: string; sent: boolean }>(`/mail/${box}/drafts`, 'POST', { ...(await complete(b, box)), ...(tried ? { send_id: tried.id } : {}) });
        if (saved.sent) {
          if (wentBefore(words(b))) { finished.current = true; onClose(true); }
          return true;
        }
        tidy(draft.current);
        draft.current = { id: saved.id, box };
        onDraft(saved.id);
        setKept({ at: new Date() });
        return true;
      } catch (e) {
        changed.current = true;
        setKept({ problem: describe(e) });
        if (!quiet) setError(describe(e));
        return false;
      }
    })();
    saving.current = work;
    try {
      return await work;
    } finally {
      savedAt.current = Date.now();
      saving.current = null;
    }
  };

  const save = async (andClose: boolean) => {
    setBusy('save');
    setError(null);
    try {
      if ((await keep(false)) && andClose) onClose(true);
    } finally {
      setBusy('');
    }
  };

  const typed = () => Boolean((editor.current?.innerText ?? '').trim() || editor.current?.querySelector('img') || subject || to || files.length);

  // Every 10 seconds, and when Inbox goes out of sight: a phone may not bring the page back.
  // One with big pictures or files takes longer between saves: each is stored whole, and a mailbox may
  // only store so much in an hour (stalwart/admin.py).
  const pause = () => {
    const bytes = (editor.current?.innerHTML.length ?? 0) * 1.4 + files.reduce((sum, f) => sum + f.size, 0) * 1.9;
    return bytes / 250; // 4 seconds for each MB
  };
  const autosave = useRef((_leaving: boolean) => undefined as void);
  autosave.current = (leaving) => {
    if (!leaving && Date.now() - savedAt.current < pause()) return;
    if (changed.current && !finished.current && !saving.current && busy !== 'upload' && typed()) void keep(true);
  };
  useEffect(() => {
    const timer = window.setInterval(() => autosave.current(false), AUTOSAVE_MS);
    const hidden = () => { if (document.visibilityState === 'hidden') autosave.current(true); };
    const leaving = (e: BeforeUnloadEvent) => { if (changed.current && !finished.current) e.preventDefault(); };
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('beforeunload', leaving);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('beforeunload', leaving);
    };
  }, []);

  const close = async () => {
    while (saving.current) await saving.current;
    if (changed.current && (typed() || draft.current)) void save(true);
    else onClose(draft.current !== null);
  };

  const discard = async () => {
    finished.current = true;
    while (saving.current) await saving.current;
    const old = draft.current;
    if (old) await api(`/mail/${old.box}/messages/change`, 'POST', { ids: [old.id], trash: true }).catch(() => undefined);
    onClose(old !== null);
  };

  const attach = async (list: FileList | null) => {
    if (!list) return;
    setBusy('upload');
    setError(null);
    try {
      for (const file of Array.from(list)) {
        if (file.size > 25 * 1024 * 1024) throw new Error(`${file.name} is bigger than 25 MB`);
        const part = await give(from, partOf(file));
        setFiles((f) => [...f, part]);
        changed.current = true;
      }
    } catch (e) {
      setError(e instanceof Error && !('status' in e) ? e.message : describe(e));
    } finally {
      setBusy('');
    }
  };

  const title = start.mode === 'forward' ? 'Forward' : start.reply ? 'Reply' : start.draft ? 'Draft' : 'New message';
  const sender = boxes.find((b) => b.id === from);
  // Every address of every mailbox they can send as: `<box id>|<address>`.
  const choices = boxes.flatMap((b) => (b.addresses?.length ? b.addresses : [b.address]).map((a) => ({
    value: `${b.id}|${a}`,
    label: `${b.sender_names?.[a] ?? (b.shared ? b.name || b.address : session.user.name)} <${a}>`,
    box: b.id,
  })));
  const chosen = `${from}|${fromAddress || sender?.address || ''}`;
  return (
    <MailWindow title={subject.trim() || title} place={place} onFront={onFront} onClose={() => void close()}>
      <form class="ui-modal__form compose" onSubmit={(e) => { e.preventDefault(); void send(); }}
            onInput={() => { changed.current = true; }}>
        <div class="ui-modal__body">
          <div class="compose__fields">
            {choices.length > 1 ? (
              <label class="compose__row"><span>From</span>
                <select value={chosen} onChange={(e) => {
                  const [box, address] = e.currentTarget.value.split('|') as [string, string];
                  setFrom(box);
                  signAs(address);
                  setFromAddress(address === boxes.find((b) => b.id === box)?.address ? '' : address);
                  changed.current = true;
                }}>
                  {choices.map((c) => (
                    // Attachments belong to one mailbox: its other addresses stay open, other mailboxes don't.
                    <option key={c.value} value={c.value} disabled={files.length > 0 && c.box !== from}>{c.label}</option>
                  ))}
                </select>
              </label>
            ) : <p class="compose__row"><span>From</span><span class="muted">{sender?.address}</span></p>}
            <label class="compose__row"><span>To</span><AddressInput box={from} value={to} onValue={setTo} autoFocus={!start.reply || start.mode === 'forward'} placeholder="name@example.com, …" /></label>
            {showCc ? (
              <>
                <label class="compose__row"><span>Cc</span><AddressInput box={from} value={cc} onValue={setCc} /></label>
                <label class="compose__row"><span>Bcc</span><AddressInput box={from} value={bcc} onValue={setBcc} /></label>
              </>
            ) : <button type="button" class="link-button compose__cc" onClick={() => setShowCc(true)}>Cc / Bcc</button>}
            <label class="compose__row"><span>Subject</span><input value={subject} onInput={(e) => setSubject(e.currentTarget.value)} /></label>
          </div>
          <RichEditor editor={editor} label="Message" initial={ready.html} onChange={() => { changed.current = true; }} onError={setError}
                      extra={<>
                        <label class="btn compose__attach"><Ic name="attach" /> Attach<input type="file" multiple hidden onChange={(e) => void attach(e.currentTarget.files)} /></label>
                        <button type="button" class="btn compose__attach" onClick={() => setFromFiles(true)}><Ic name="folders" /> From Files</button>
                      </>} />
          {files.length > 0 && (
            <ul class="attachments">
              {files.map((f) => (
                <li key={f.key}><Ic name="attach" /> {f.name} <span class="muted">{sizeText(f.size)}</span>{' '}
                  <button type="button" class="link-button" onClick={() => { setFiles(files.filter((x) => x !== f)); changed.current = true; }}>Remove</button></li>
              ))}
            </ul>
          )}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy === 'send'} disabled={busy !== '' && busy !== 'send'}>Send</Button>
          <Button busy={busy === 'save'} disabled={busy === 'send'} onClick={() => void save(false)}>Save draft</Button>
          {waiting ? <span class="muted compose__kept" role="status">Checking it went…</span>
            : busy === 'upload' ? <span class="muted">Attaching…</span>
            : kept && <span class="muted compose__kept" role="status">{'at' in kept
              ? <><Ic name="check" /> <span class="compose__kept-more">Draft saved</span> {kept.at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</>
              : <span title={kept.problem}><span class="compose__kept-more">Draft</span> not saved yet<span class="compose__kept-more">: trying again</span></span>}</span>}
          <Button variant="danger" disabled={busy !== ''} onClick={() => void discard()}>Discard</Button>
        </div>
      </form>
      {fromFiles && (
        <FilesPicker mode="files" title="Attach from Files" busy={picking === '…'} error={picking && picking !== '…' ? picking : null}
                     action={(chosen) => (chosen.length ? `Attach ${chosen.length === 1 ? chosen[0]!.name : `${chosen.length} files`}` : 'Choose files')}
                     onClose={() => { setFromFiles(false); setPicking(null); }}
                     onPick={(_, chosen) => {
                       setPicking('…');
                       api<{ data: Uploaded[] }>(`/mail/${from}/attachments/from-files`, 'POST', { ids: chosen.map((c) => c.id) })
                         .then((got) => { setFiles((f) => [...f, ...got.data.map(partKept)]); changed.current = true; setFromFiles(false); setPicking(null); })
                         .catch((e) => setPicking(describe(e)));
                     }} />
      )}
    </MailWindow>
  );
}

/** Who a message is to, as typed ("Ada <ada@x.com>, bo@y.com"), with the mailbox's contacts
 * suggested for the address being typed: by name or address, chosen with a click, Enter or Tab. */
function AddressInput({ box, value, onValue, placeholder, autoFocus }: {
  box: string; value: string; onValue: (v: string) => void; placeholder?: string; autoFocus?: boolean;
}) {
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  useEffect(() => {
    let current = true;
    void contactsOf(box).then((c) => current && setContacts(c));
    return () => { current = false; };
  }, [box]);
  const cut = value.lastIndexOf(',');
  const typing = value.slice(cut + 1).trim().toLowerCase();
  const already = new Set(value.toLowerCase().match(/[^\s<>,;"]+@[^\s<>,;"]+/g) ?? []);
  const found = typing.length < 1 ? [] : contacts
    .filter((c) => !already.has(c.email.toLowerCase()) || c.email.toLowerCase() === typing)
    .filter((c) => `${c.name} ${c.emails.join(' ')}`.toLowerCase().includes(typing))
    .slice(0, 8);
  const shown = open && found.length > 0 && !(found.length === 1 && found[0]!.email.toLowerCase() === typing);
  const choose = (c: Contact) => {
    const before = cut >= 0 ? `${value.slice(0, cut + 1)} ` : '';
    const name = c.name && !/[,<>"]/.test(c.name) ? `${c.name} <${c.email}>` : c.email;
    onValue(`${before}${name}, `.replace(/^\s+/, ''));
    setOpen(false);
    setAt(0);
  };
  return (
    <span class="suggest">
      <input value={value} placeholder={placeholder} autoFocus={autoFocus} autoComplete="off" role="combobox"
             aria-expanded={shown} aria-autocomplete="list"
             onInput={(e) => { onValue(e.currentTarget.value); setOpen(true); setAt(0); }}
             onBlur={() => setTimeout(() => setOpen(false), 150)}
             onKeyDown={(e) => {
               if (!shown) return;
               if (e.key === 'ArrowDown') { e.preventDefault(); setAt((at + 1) % found.length); }
               else if (e.key === 'ArrowUp') { e.preventDefault(); setAt((at - 1 + found.length) % found.length); }
               else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); choose(found[at] ?? found[0]!); }
               else if (e.key === 'Escape') { e.preventDefault(); setOpen(false); }
             }} />
      {shown && (
        <ul class="suggest__list" role="listbox">
          {found.map((c, i) => (
            <li key={c.id} role="option" aria-selected={i === at}>
              <button type="button" class={`suggest__item${i === at ? ' is-on' : ''}`}
                      onMouseDown={(e) => { e.preventDefault(); choose(c); }}>
                <span>{c.name || c.email}</span>{c.name && <small>{c.email}</small>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </span>
  );
}
