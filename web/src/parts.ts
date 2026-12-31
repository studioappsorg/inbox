/**
 * The files and pictures of a message being written, held here until it's sent. The server is given
 * each one once, and again when its copy there may have gone (it keeps an upload for an hour unless
 * something uses it), so a message left open all afternoon still saves and sends whole, and a saved
 * draft never depends on the one it replaced.
 */

import { apiUrl, upload, type Attachment, type Uploaded } from './api';
import { reach } from './reach';
import { UserError } from './ui';

/** A file of the message. Without `file` it's one the server keeps by itself (from Files). */
export interface Part extends Uploaded {
  /** What it is on this page: its blob_id changes when it's uploaded again. */
  key: string;
  file?: File;
  /** When, and to which mailbox, it was last uploaded. */
  given?: { at: number; box: string };
}

const FRESH_MS = 30 * 60_000;
const MOST_PICTURES = 10 * 1024 * 1024;
let made = 0;

export const partOf = (file: File): Part => ({ key: `part-${++made}`, blob_id: '', name: file.name, type: file.type || 'application/octet-stream', size: file.size, file });
export const partKept = (u: Uploaded): Part => ({ ...u, key: `part-${++made}` });

/** Make sure the server has it now. */
export async function give(box: string, part: Part): Promise<Part> {
  if (!part.file || (part.blob_id && part.given && part.given.box === box && Date.now() - part.given.at < FRESH_MS)) return part;
  const at = Date.now();
  const done = await upload<Uploaded>(`/mail/${box}/attachments`, part.file);
  part.blob_id = done.blob_id;
  part.given = { at, box };
  return part;
}

const DATA = /(<img\b[^>]*?\bsrc\s*=\s*")(data:(image\/(?:png|jpeg|gif|webp));base64,([^"]+))"/gi;

function fileFrom(base64: string, type: string): File {
  const text = atob(base64.replace(/\s+/g, ''));
  return new File([Uint8Array.from(text, (c) => c.charCodeAt(0))], `picture.${type.slice(6)}`, { type });
}

/** The pictures in a message's text, each uploaded once however often the text is saved. */
export class Pictures {
  private known = new Map<string, Part>();

  /** The text with each picture's address on the server in place of the picture itself. */
  async lighten(box: string, html: string): Promise<string> {
    const found = new Map<string, Part>();
    for (const m of html.matchAll(DATA)) {
      const whole = m[2]!;
      if (!found.has(whole)) found.set(whole, this.known.get(whole) ?? partOf(fileFrom(m[4]!, m[3]!.toLowerCase())));
    }
    this.known = found; // those taken out of the text are let go
    if ([...found.values()].reduce((sum, p) => sum + p.size, 0) > MOST_PICTURES) {
      throw new UserError("Pictures in a message's text can be up to 10 MB together. Make them smaller, or attach them instead.");
    }
    for (const part of found.values()) await give(box, part);
    return html.replace(DATA, (_, before: string, whole: string) => `${before}upload:${found.get(whole)!.blob_id};${found.get(whole)!.type}"`);
  }
}

const dataUrl = (blob: Blob): Promise<string> => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(String(reader.result));
  reader.onerror = () => fail(new Error("A picture couldn't be read."));
  reader.readAsDataURL(blob);
});

/** A saved draft's own files and pictures, fetched so they no longer depend on it. */
export async function takeOut(box: string, id: string, html: string, attachments: Attachment[]): Promise<{ html: string; parts: Part[] }> {
  const page = document.createElement('template');
  page.innerHTML = html;
  const pictures = Array.from(page.content.querySelectorAll('img'));
  const parts: Part[] = [];
  for (const a of attachments) {
    const shown = pictures.filter((img) => (img.getAttribute('src') ?? '').includes(a.blob_id));
    const answer = await reach(apiUrl(`/mail/${box}/messages/${id}/blobs/${encodeURIComponent(a.blob_id)}?name=${encodeURIComponent(a.name)}`), { credentials: 'same-origin' });
    if (!answer.ok) throw new UserError(`“${a.name}” couldn't be fetched.`);
    const blob = new Blob([await answer.arrayBuffer()], { type: a.type });
    if (shown.length) {
      const src = await dataUrl(blob);
      shown.forEach((img) => img.setAttribute('src', src));
    } else parts.push(partOf(new File([blob], a.name, { type: a.type })));
  }
  return { html: page.innerHTML, parts };
}
