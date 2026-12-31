/**
 * My Vault's encryption, the browser's half (docs/Vault-Design.md §2). Layer 2: everything in an item but
 * its name and kind is locked here, with a key only the person's passphrase (or their recovery code) unlocks, before anything
 * reaches the server. The server then seals everything again with Inbox's own key (layer 1).
 *
 *   passphrase ─ Argon2id ─► passphrase key ─┐
 *   recovery code ─ HKDF ──► recovery key ───┼─ each unlocks a copy of ─► vault key ─ AES-GCM ─► an item's secrets
 *
 * Standard building blocks only: Argon2id (hash-wasm), HKDF-SHA-256 and AES-256-GCM (WebCrypto).
 * Every sealed value names its version and what it is (as AES-GCM's additional data), so a value
 * can't be moved from one place to another, or one item to another, without failing to open.
 *
 * Format, version 1 (the server and the tests in server/tests/test_vault.py read the same):
 *   sealed  = "v1." + base64url(iv, 12 bytes) + "." + base64url(AES-256-GCM ciphertext and tag)
 *   kdf     = { name: "argon2id", memory: 65536 (KiB), iterations: 3, parallelism: 1, salt: base64url(16 bytes) }
 *   recovery code = 25 base32 letters in five groups (125 bits), e.g. "K7Q2M-…"; its key is
 *                   HKDF-SHA-256(code bytes, salt = the kdf salt, info = "inbox-myvault-v1:recovery")
 *   additional data: "inbox-myvault-v1:passphrase", "inbox-myvault-v1:recovery", "inbox-myvault-v1:item:<id>"
 */

import { argon2id } from 'hash-wasm';

export const VERSION = 'v1';
const AD = 'inbox-myvault-v1';

export interface Kdf {
  name: 'argon2id';
  memory: number;
  iterations: number;
  parallelism: number;
  salt: string;
}

/** What the server keeps for a vault: the vault key, locked twice. */
export interface LockedKeys {
  kdf: Kdf;
  by_passphrase: string;
  by_recovery: string;
}

export const DEFAULT_KDF = { name: 'argon2id', memory: 65536, iterations: 3, parallelism: 1 } as const;

const subtle = (): SubtleCrypto => globalThis.crypto.subtle;
const encoder = new TextEncoder();

export function random(n: number): Uint8Array {
  return globalThis.crypto.getRandomValues(new Uint8Array(n));
}

export function b64(bytes: Uint8Array): string {
  let text = '';
  for (const b of bytes) text += String.fromCharCode(b);
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function unb64(text: string): Uint8Array {
  const plain = text.replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(plain + '='.repeat((4 - (plain.length % 4)) % 4));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** Wrong passphrase, wrong recovery code, or a value that was changed or moved. */
export class CantOpen extends Error {
  constructor(message = "That doesn't open it") {
    super(message);
  }
}

async function aesKey(raw: Uint8Array, usage: KeyUsage[]): Promise<CryptoKey> {
  return subtle().importKey('raw', raw as BufferSource, { name: 'AES-GCM' }, false, usage);
}

async function seal(key: CryptoKey, plain: Uint8Array, ad: string): Promise<string> {
  const iv = random(12);
  const sealed = new Uint8Array(
    await subtle().encrypt({ name: 'AES-GCM', iv: iv as BufferSource, additionalData: encoder.encode(ad) }, key, plain as BufferSource),
  );
  return `${VERSION}.${b64(iv)}.${b64(sealed)}`;
}

async function open(key: CryptoKey, value: string, ad: string): Promise<Uint8Array> {
  const parts = value.split('.');
  if (parts.length !== 3 || parts[0] !== VERSION) throw new CantOpen('Not something My Vault made');
  try {
    return new Uint8Array(
      await subtle().decrypt(
        { name: 'AES-GCM', iv: unb64(parts[1]!) as BufferSource, additionalData: encoder.encode(ad) },
        key,
        unb64(parts[2]!) as BufferSource,
      ),
    );
  } catch {
    throw new CantOpen();
  }
}

/** The key a passphrase makes (Argon2id: slow on purpose, so guessing is slow too). */
export async function passphraseKey(passphrase: string, kdf: Kdf): Promise<Uint8Array> {
  if (kdf.name !== 'argon2id') throw new CantOpen('Not a key My Vault knows how to make');
  return argon2id({
    password: passphrase.normalize('NFC'),
    salt: unb64(kdf.salt),
    parallelism: kdf.parallelism,
    iterations: kdf.iterations,
    memorySize: kdf.memory,
    hashLength: 32,
    outputType: 'binary',
  });
}

// ---------------------------------------------------------------------------- the recovery code

const BASE32 = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'; // no I, O, 0 or 1: easy to read back

/** A new recovery code: 25 letters and digits in five groups (125 random bits). */
export function newRecoveryCode(): string {
  const bytes = random(25);
  const letters = Array.from(bytes, (b) => BASE32[b & 31]).join('');
  return letters.match(/.{5}/g)!.join('-');
}

/** The code as typed (any case, with or without spaces and dashes) in its one true form. */
export function tidyRecoveryCode(typed: string): string | null {
  const clean = typed.toUpperCase().replace(/[\s-]/g, '');
  if (clean.length !== 25 || [...clean].some((c) => !BASE32.includes(c))) return null;
  return clean.match(/.{5}/g)!.join('-');
}

async function recoveryKey(code: string, kdf: Kdf): Promise<Uint8Array> {
  const tidy = tidyRecoveryCode(code);
  if (!tidy) throw new CantOpen("That isn't a recovery code");
  const base = await subtle().importKey('raw', encoder.encode(tidy) as BufferSource, 'HKDF', false, ['deriveBits']);
  const bits = await subtle().deriveBits(
    { name: 'HKDF', hash: 'SHA-256', salt: unb64(kdf.salt) as BufferSource, info: encoder.encode(`${AD}:recovery`) },
    base,
    256,
  );
  return new Uint8Array(bits);
}

// ---------------------------------------------------------------------------- the vault key

/** An unlocked vault: its key, in this page's memory only. */
export class Unlocked {
  private constructor(private readonly key: CryptoKey, private readonly raw: Uint8Array) {}

  static async from(raw: Uint8Array): Promise<Unlocked> {
    return new Unlocked(await aesKey(raw, ['encrypt', 'decrypt']), raw);
  }

  /** An item's secrets, locked for the server to keep. Bound to the item's id. */
  async lockSecrets(itemId: string, secrets: Record<string, string>): Promise<string> {
    return seal(this.key, encoder.encode(JSON.stringify(secrets)), `${AD}:item:${itemId}`);
  }

  async openSecrets(itemId: string, sealed: string): Promise<Record<string, string>> {
    const found: unknown = JSON.parse(new TextDecoder().decode(await open(this.key, sealed, `${AD}:item:${itemId}`)));
    if (!found || typeof found !== 'object' || Array.isArray(found)) throw new CantOpen();
    return found as Record<string, string>;
  }

  /** The same vault key, locked again with a new passphrase (the recovery code's copy stays). */
  async relock(passphrase: string, keys: LockedKeys): Promise<LockedKeys> {
    const kdf: Kdf = { ...DEFAULT_KDF, salt: keys.kdf.salt };
    // The recovery code's copy was made with this salt, so it's kept; only the passphrase's changes.
    const byPassphrase = await seal(await aesKey(await passphraseKey(passphrase, kdf), ['encrypt']), this.raw, `${AD}:passphrase`);
    return { kdf, by_passphrase: byPassphrase, by_recovery: keys.by_recovery };
  }
}

/** A new vault: its key, locked with the passphrase and with a new recovery code. */
export async function newVault(passphrase: string): Promise<{ keys: LockedKeys; recoveryCode: string; vault: Unlocked }> {
  const raw = random(32);
  const kdf: Kdf = { ...DEFAULT_KDF, salt: b64(random(16)) };
  const recoveryCode = newRecoveryCode();
  const byPassphrase = await seal(await aesKey(await passphraseKey(passphrase, kdf), ['encrypt']), raw, `${AD}:passphrase`);
  const byRecovery = await seal(await aesKey(await recoveryKey(recoveryCode, kdf), ['encrypt']), raw, `${AD}:recovery`);
  return { keys: { kdf, by_passphrase: byPassphrase, by_recovery: byRecovery }, recoveryCode, vault: await Unlocked.from(raw) };
}

/** Unlock with the passphrase. CantOpen: that isn't it. */
export async function unlock(passphrase: string, keys: LockedKeys): Promise<Unlocked> {
  const key = await aesKey(await passphraseKey(passphrase, keys.kdf), ['decrypt']);
  return Unlocked.from(await open(key, keys.by_passphrase, `${AD}:passphrase`));
}

/** Unlock with the recovery code (a forgotten passphrase). CantOpen: that isn't it. */
export async function unlockWithRecoveryCode(code: string, keys: LockedKeys): Promise<Unlocked> {
  const key = await aesKey(await recoveryKey(code, keys.kdf), ['decrypt']);
  return Unlocked.from(await open(key, keys.by_recovery, `${AD}:recovery`));
}

/** A new item id: made here, because each item's secrets are bound to it before the server sees them. */
export function newItemId(): string {
  return `vlt_${b64(random(18))}`;
}

// ---------------------------------------------------------------------------- passwords

const WORDS_SAFE = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const SYMBOLS = '!#$%&*+-=?@^_';

/** A random password: letters and digits (none that look alike), with symbols unless asked not to. */
export function generatePassword(length = 20, symbols = true): string {
  const alphabet = symbols ? WORDS_SAFE + SYMBOLS : WORDS_SAFE;
  const out: string[] = [];
  while (out.length < length) {
    for (const b of random(length * 2)) {
      // Rejection sampling: no letter is likelier than another.
      if (b < 256 - (256 % alphabet.length) && out.length < length) out.push(alphabet[b % alphabet.length]!);
    }
  }
  return out.join('');
}

/** Roughly how hard a passphrase or password is to guess: 0 (very weak) to 4 (strong). */
export function strength(text: string): { score: 0 | 1 | 2 | 3 | 4; label: string } {
  let pool = 0;
  if (/[a-z]/.test(text)) pool += 26;
  if (/[A-Z]/.test(text)) pool += 26;
  if (/[0-9]/.test(text)) pool += 10;
  if (/[^A-Za-z0-9]/.test(text)) pool += 33;
  const unique = new Set(text).size;
  const bits = Math.min(text.length, unique * 2) * Math.log2(Math.max(pool, 1));
  const score = bits < 28 ? 0 : bits < 45 ? 1 : bits < 60 ? 2 : bits < 80 ? 3 : 4;
  return { score, label: ['Very weak', 'Weak', 'Fair', 'Good', 'Strong'][score]! };
}
