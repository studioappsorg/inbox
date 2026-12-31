/**
 * Only I can read my mail (design §8.2), the browser's half. Loaded only when it's needed (it's
 * big): making a key, unlocking it with the passphrase, and decrypting a message to show it.
 *
 * The private key never leaves the browser readable. Inbox keeps it locked with the passphrase,
 * which only the person knows; unlocked, it lives in this page's memory until it's closed or
 * reloaded.
 */

import DOMPurify from 'dompurify';
import * as openpgp from 'openpgp';
import PostalMime from 'postal-mime';

export interface MadeKey {
  /** For the mail server, which encrypts new mail with it. */
  publicKey: string;
  /** Locked with the passphrase: what Inbox keeps. */
  lockedPrivateKey: string;
  /** Not locked: the recovery file, for when the passphrase is forgotten. */
  recovery: string;
}

/** A new key pair (Curve25519, the kind Thunderbird and phones' OpenPGP apps read too). */
export async function makeKey(name: string, email: string, passphrase: string): Promise<MadeKey> {
  const { privateKey, publicKey } = await openpgp.generateKey({
    type: 'ecc', curve: 'curve25519Legacy', userIDs: [{ name, email }], format: 'object',
  });
  const locked = await openpgp.encryptKey({ privateKey, passphrase });
  return { publicKey: publicKey.armor(), lockedPrivateKey: locked.armor(), recovery: privateKey.armor() };
}

let unlocked: openpgp.PrivateKey | null = null;

export const isUnlocked = (): boolean => unlocked !== null;
export function forget(): void { unlocked = null; }

/** Unlock the key Inbox keeps with the passphrase. False: that isn't the passphrase. */
export async function unlock(lockedArmored: string, passphrase: string): Promise<boolean> {
  const privateKey = await openpgp.readPrivateKey({ armoredKey: lockedArmored });
  try {
    unlocked = await openpgp.decryptKey({ privateKey, passphrase });
    return true;
  } catch {
    return false;
  }
}

/** The same key locked with a new passphrase: from the old passphrase, or the recovery file. */
export async function relock(
  from: { locked: string; passphrase: string } | { recovery: string }, newPassphrase: string,
): Promise<string> {
  let open: openpgp.PrivateKey;
  if ('recovery' in from) {
    open = await openpgp.readPrivateKey({ armoredKey: from.recovery });
    if (!open.isDecrypted()) throw new Error("That file is locked: it isn't the recovery file.");
  } else {
    const locked = await openpgp.readPrivateKey({ armoredKey: from.locked });
    try {
      open = await openpgp.decryptKey({ privateKey: locked, passphrase: from.passphrase });
    } catch {
      throw new Error("That isn't your current passphrase.");
    }
  }
  return (await openpgp.encryptKey({ privateKey: open, passphrase: newPassphrase })).armor();
}

/** Encrypt something to the person's own key (its public half, from the locked key Inbox keeps:
 * no passphrase needed). Only their key can open it again: a locked note. */
export async function sealForMe(lockedArmored: string, data: Uint8Array): Promise<string> {
  const key = await openpgp.readPrivateKey({ armoredKey: lockedArmored });
  const message = await openpgp.createMessage({ binary: data });
  return (await openpgp.encrypt({ message, encryptionKeys: key.toPublic(), format: 'armored' })) as string;
}

export interface Opened {
  html: string;
  text: string;
  attachments: Array<{ name: string; type: string; size: number; url: string; file: Blob }>;
  /** Pictures from other websites were left out (they'd tell the sender it was opened). */
  remoteHeld: boolean;
}

/** Decrypt a message's encrypted part and turn it into something safe to show. */
export async function open(armored: string, showRemote = false): Promise<Opened> {
  if (!unlocked) throw new Error('locked');
  const message = await openpgp.readMessage({ armoredMessage: armored });
  const { data } = await openpgp.decrypt({ message, decryptionKeys: unlocked, format: 'binary' });
  // The encrypted part is a MIME body part with its own headers: give it a minimal envelope.
  const bytes = data as Uint8Array;
  const parsed = await PostalMime.parse(bytes);
  const urls = new Map<string, string>();
  const attachments: Opened['attachments'] = [];
  for (const a of parsed.attachments) {
    const content = typeof a.content === 'string' ? new TextEncoder().encode(a.content) : new Uint8Array(a.content);
    const file = new Blob([content], { type: a.mimeType || 'application/octet-stream' });
    const url = URL.createObjectURL(file);
    // The reader's frame has no origin of its own, so it can't open this page's blob: addresses.
    if (a.contentId && /^image\/(png|jpeg|gif|webp)$/i.test(a.mimeType)) urls.set(a.contentId.replace(/^<|>$/g, ''), dataUrl(a.mimeType, content));
    if (a.disposition !== 'inline' || !a.contentId) {
      attachments.push({ name: a.filename || 'attachment', type: a.mimeType, size: content.byteLength, url, file });
    }
  }
  let remoteHeld = false;
  const html = parsed.html
    ? DOMPurify.sanitize(parsed.html, { WHOLE_DOCUMENT: false, FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form', 'base', 'meta', 'link'] })
    : '';
  const shown = html ? rewriteImages(html, urls, showRemote, () => { remoteHeld = true; }) : textToHtml(parsed.text ?? '');
  return { html: shown, text: parsed.text ?? '', attachments, remoteHeld };
}

function dataUrl(type: string, content: Uint8Array): string {
  let text = '';
  for (let i = 0; i < content.length; i += 0x8000) text += String.fromCharCode(...content.subarray(i, i + 0x8000));
  return `data:${type.toLowerCase()};base64,${btoa(text)}`;
}

/** A picture there's nothing to show for becomes its description, as in sanitize.py's name_missing. */
function nameInstead(img: HTMLImageElement): void {
  const alt = (img.getAttribute('alt') ?? '').trim();
  const words = img.ownerDocument.createElement('span');
  words.className = 'ib-no-picture';
  words.textContent = alt;
  if (alt) img.replaceWith(words); else img.remove();
}

function rewriteImages(html: string, cids: Map<string, string>, showRemote: boolean, held: () => void): string {
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, 'text/html');
  doc.querySelectorAll('img').forEach((img) => {
    const src = img.getAttribute('src') ?? '';
    if (src.startsWith('cid:')) {
      const url = cids.get(src.slice(4));
      if (url) img.setAttribute('src', url); else nameInstead(img);
    } else if (/^https?:/i.test(src) && !showRemote) {
      nameInstead(img);
      held();
    }
  });
  doc.querySelectorAll('a').forEach((a) => { a.setAttribute('target', '_blank'); a.setAttribute('rel', 'noopener noreferrer'); });
  return doc.body.firstElementChild?.innerHTML ?? '';
}

function textToHtml(text: string): string {
  const escaped = text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);
  return `<div style="white-space:pre-wrap">${escaped}</div>`;
}
