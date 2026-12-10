/**
 * Writing a message, in a pop-up over the list: new, reply, reply all, forward, or a draft
 * opened again. Bold, italic, lists and links; attachments; the signature from My settings.
 * Drafts save when you close it, so nothing typed is lost.
 */

import { Button, Modal, Notice } from '@studioapps/ui';
import { useEffect, useRef, useState } from 'preact/hooks';
import { api, upload, sizeText, who, type DraftBody, type MessageDetail, type MyBox, type Prefs, type Uploaded } from '../api';
import { useSession } from '../session';
import { addressesText, describe, parseAddresses } from '../ui';

export interface ComposeStart {
  box: string;
  reply?: MessageDetail;
  mode?: 'reply' | 'all' | 'forward';
  draft?: string;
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

export function Compose({ start, boxes, onClose }: { start: ComposeStart; boxes: MyBox[]; onClose: (sent: boolean) => void }) {
  const { session } = useSession();
  const [from, setFrom] = useState(start.box);
  const [to, setTo] = useState('');
  const [cc, setCc] = useState('');
  const [bcc, setBcc] = useState('');
  const [showCc, setShowCc] = useState(false);
  const [subject, setSubject] = useState('');
  const [files, setFiles] = useState<Uploaded[]>([]);
  const [draftId, setDraftId] = useState<string | null>(start.draft ?? null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'' | 'send' | 'save' | 'upload'>('');
  const editor = useRef<HTMLDivElement>(null);
  const changed = useRef(false);

  useEffect(() => {
    const m = start.reply;
    const setBody = (html: string) => {
      if (editor.current) editor.current.innerHTML = html;
    };
    const signature = api<Prefs>('/me/prefs').then((p) => p.signature).catch(() => '');
    if (start.draft) {
      api<MessageDetail>(`/mail/${start.box}/messages/${start.draft}?keep_unread=1`).then((d) => {
        setTo(addressesText(d.to));
        setCc(addressesText(d.cc));
        setBcc(addressesText(d.bcc));
        setShowCc(d.cc.length + d.bcc.length > 0);
        setSubject(d.subject);
        setBody(d.html);
      }).catch((e: unknown) => setError(describe(e)));
      return;
    }
    void signature.then((sig) => {
      const signed = sig ? `<p><br></p><div class="signature">${sig}</div>` : '';
      if (!m) return setBody(`<p><br></p>${signed}`);
      const mine = boxes.find((b) => b.id === start.box)?.address.toLowerCase();
      if (start.mode === 'forward') {
        setSubject(prefix(m.subject, 'Fwd:'));
        setBody(`<p><br></p>${signed}${forwarded(m)}`);
        return;
      }
      const replyTo = m.reply_to.length ? m.reply_to : m.from;
      setTo(addressesText(replyTo));
      if (start.mode === 'all') {
        const others = [...m.to, ...m.cc].filter((a) => a.email.toLowerCase() !== mine && !replyTo.some((r) => r.email === a.email));
        setCc(addressesText(others));
        setShowCc(others.length > 0);
      }
      setSubject(prefix(m.subject, 'Re:'));
      setBody(`<p><br></p>${signed}${quoted(m)}`);
    });
  }, []);

  const body = (): DraftBody | null => {
    const lists = [parseAddresses(to), parseAddresses(cc), parseAddresses(bcc)];
    const bad = lists.flatMap((l) => l.bad);
    if (bad.length) {
      setError(`These don't look like email addresses: ${bad.join(', ')}`);
      return null;
    }
    return {
      to: lists[0]!.list, cc: lists[1]!.list, bcc: lists[2]!.list, subject,
      html: editor.current?.innerHTML ?? '',
      attachments: files.map((f) => ({ blob_id: f.blob_id, name: f.name, type: f.type })),
      in_reply_to: start.reply && start.mode !== 'forward' ? start.reply.id : null,
      forward_of: start.reply && start.mode === 'forward' ? start.reply.id : null,
      draft_id: draftId,
    };
  };

  const send = async () => {
    const b = body();
    if (!b) return;
    if (!b.to.length && !b.cc.length && !b.bcc.length) return setError('Who is it to? Add at least one address.');
    setBusy('send');
    setError(null);
    try {
      await api(`/mail/${from}/send`, 'POST', b);
      onClose(true);
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy('');
    }
  };

  const save = async (andClose: boolean) => {
    const b = body();
    if (!b) return;
    setBusy('save');
    try {
      const saved = await api<{ id: string }>(`/mail/${from}/drafts`, 'POST', b);
      setDraftId(saved.id);
      changed.current = false;
      if (andClose) onClose(true);
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy('');
    }
  };

  const close = () => {
    const typed = (editor.current?.innerText ?? '').trim().length > 0 || subject || to;
    if (changed.current && typed) void save(true);
    else onClose(false);
  };

  const attach = async (list: FileList | null) => {
    if (!list) return;
    setBusy('upload');
    setError(null);
    try {
      for (const file of Array.from(list)) {
        if (file.size > 25 * 1024 * 1024) throw new Error(`${file.name} is bigger than 25 MB`);
        const done = await upload<Uploaded>(`/mail/${from}/attachments`, file);
        setFiles((f) => [...f, done]);
        changed.current = true;
      }
    } catch (e) {
      setError(e instanceof Error && !('status' in e) ? e.message : describe(e));
    } finally {
      setBusy('');
    }
  };

  const format = (command: string, value?: string) => {
    editor.current?.focus();
    document.execCommand(command, false, value);
    changed.current = true;
  };

  const title = start.mode === 'forward' ? 'Forward' : start.reply ? 'Reply' : start.draft ? 'Draft' : 'New message';
  const sender = boxes.find((b) => b.id === from);
  return (
    <Modal title={title} onClose={close}>
      <form class="ui-modal__form compose" onSubmit={(e) => { e.preventDefault(); void send(); }}
            onInput={() => { changed.current = true; }}>
        <div class="ui-modal__body">
          <div class="compose__fields">
            {boxes.length > 1 ? (
              <label class="compose__row"><span>From</span>
                <select value={from} onChange={(e) => setFrom(e.currentTarget.value)} disabled={files.length > 0}
                        title={files.length > 0 ? 'Remove the attachments to send from another address' : undefined}>
                  {boxes.map((b) => <option key={b.id} value={b.id}>{b.shared ? `${b.name || b.address} <${b.address}>` : `${session.user.name} <${b.address}>`}</option>)}
                </select>
              </label>
            ) : <p class="compose__row"><span>From</span><span class="muted">{sender?.address}</span></p>}
            <label class="compose__row"><span>To</span><input value={to} onInput={(e) => setTo(e.currentTarget.value)} autoFocus={!start.reply || start.mode === 'forward'} placeholder="name@example.com, …" /></label>
            {showCc ? (
              <>
                <label class="compose__row"><span>Cc</span><input value={cc} onInput={(e) => setCc(e.currentTarget.value)} /></label>
                <label class="compose__row"><span>Bcc</span><input value={bcc} onInput={(e) => setBcc(e.currentTarget.value)} /></label>
              </>
            ) : <button type="button" class="link-button compose__cc" onClick={() => setShowCc(true)}>Cc / Bcc</button>}
            <label class="compose__row"><span>Subject</span><input value={subject} onInput={(e) => setSubject(e.currentTarget.value)} /></label>
          </div>
          <div class="compose__tools" role="toolbar" aria-label="Formatting">
            <button type="button" class="btn" onClick={() => format('bold')} aria-label="Bold"><b>B</b></button>
            <button type="button" class="btn" onClick={() => format('italic')} aria-label="Italic"><i>I</i></button>
            <button type="button" class="btn" onClick={() => format('underline')} aria-label="Underline"><u>U</u></button>
            <button type="button" class="btn" onClick={() => format('insertUnorderedList')} aria-label="Bulleted list">• List</button>
            <button type="button" class="btn" onClick={() => format('insertOrderedList')} aria-label="Numbered list">1. List</button>
            <button type="button" class="btn" onClick={() => {
              const url = prompt('Link to (https://…)');
              if (url && /^(https?:|mailto:)/i.test(url)) format('createLink', url);
            }} aria-label="Link">🔗 Link</button>
            <label class="btn compose__attach">📎 Attach<input type="file" multiple hidden onChange={(e) => void attach(e.currentTarget.files)} /></label>
          </div>
          <div class="compose__editor" ref={editor} contentEditable role="textbox" aria-multiline="true" aria-label="Message" />
          {files.length > 0 && (
            <ul class="attachments">
              {files.map((f) => (
                <li key={f.blob_id}>📎 {f.name} <span class="muted">{sizeText(f.size)}</span>{' '}
                  <button type="button" class="link-button" onClick={() => setFiles(files.filter((x) => x !== f))}>Remove</button></li>
              ))}
            </ul>
          )}
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy === 'send'} disabled={busy !== '' && busy !== 'send'}>Send</Button>
          <Button busy={busy === 'save'} disabled={busy === 'send'} onClick={() => void save(false)}>{draftId ? 'Saved ✓ Save again' : 'Save draft'}</Button>
          {busy === 'upload' && <span class="muted">Attaching…</span>}
          <Button variant="danger" disabled={busy !== ''} onClick={() => {
            if (draftId) void api(`/mail/${from}/messages/change`, 'POST', { ids: [draftId], trash: true }).finally(() => onClose(true));
            else onClose(false);
          }}>Discard</Button>
        </div>
      </form>
    </Modal>
  );
}
