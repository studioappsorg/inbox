/**
 * My Vault's items: their kinds and fields, which fields are secrets (locked in the browser), and
 * moving them in and out as CSV. Shared by the My Vault screen and the one-off export page.
 */

export type Kind = 'login' | 'bank' | 'card' | 'note' | 'wifi';

export interface FieldDef {
  key: string;
  label: string;
  /** Locked with the passphrase (layer 2). Publicly known details (bank account numbers, BSB) aren't. */
  secret?: boolean;
  multiline?: boolean;
  /** A password to generate. */
  generate?: boolean;
  type?: 'url' | 'text';
}

export const KINDS: Array<{ kind: Kind; one: string; many: string }> = [
  { kind: 'login', one: 'Login', many: 'Logins' },
  { kind: 'bank', one: 'Bank account', many: 'Bank accounts' },
  { kind: 'card', one: 'Card', many: 'Cards' },
  { kind: 'note', one: 'Secure note', many: 'Secure notes' },
  { kind: 'wifi', one: 'Wi-Fi or device', many: 'Wi-Fi and devices' },
];

export const FIELDS: Record<Kind, FieldDef[]> = {
  login: [
    { key: 'url', label: 'Website', type: 'url' },
    { key: 'username', label: 'Username or email' },
    { key: 'password', label: 'Password', secret: true, generate: true },
    { key: 'totp', label: 'One-time code key (2FA)', secret: true },
  ],
  bank: [
    { key: 'bank', label: 'Bank' },
    { key: 'account_name', label: 'Account name' },
    { key: 'bsb', label: 'BSB or sort code' },
    { key: 'account_number', label: 'Account number' },
    { key: 'username', label: 'Online banking username' },
    { key: 'banking_password', label: 'Online banking password', secret: true, generate: true },
    { key: 'pin', label: 'PIN', secret: true },
  ],
  card: [
    { key: 'cardholder', label: 'Name on card' },
    { key: 'number', label: 'Card number', secret: true },
    { key: 'expiry', label: 'Expiry (MM/YY)' },
    { key: 'cvv', label: 'Security code (CVV)', secret: true },
    { key: 'pin', label: 'PIN', secret: true },
  ],
  note: [{ key: 'text', label: 'Note', secret: true, multiline: true }],
  wifi: [
    { key: 'network', label: 'Network or device' },
    { key: 'username', label: 'Username' },
    { key: 'password', label: 'Password', secret: true, generate: true },
  ],
};

/** What the server keeps for an item (layer 1 seals all of it; `secrets` is already locked). */
export interface Stored {
  id: string;
  kind: Kind;
  name: string;
  data: Record<string, string>;
  secrets: string;
  created_at?: string;
  updated_at?: string;
}

/** An item opened: its plain details and, once unlocked, its secrets. */
export interface Opened extends Stored {
  plain: Record<string, string>;
}

export const kindName = (kind: Kind) => KINDS.find((k) => k.kind === kind)?.one ?? kind;

/** What shows under an item's name in the list. */
export function subtitle(item: Stored): string {
  const d = item.data;
  switch (item.kind) {
    case 'login': return d.username || hostOf(d.url ?? '') || '';
    case 'bank': return [d.bank, d.account_number && `…${d.account_number.slice(-4)}`].filter(Boolean).join(' ');
    case 'card': return d.last4 ? `•••• ${d.last4}` : d.cardholder || '';
    case 'wifi': return d.network || '';
    default: return '';
  }
}

export function hostOf(url: string): string {
  try { return new URL(url.includes('://') ? url : `https://${url}`).hostname.replace(/^www\./, ''); } catch { return ''; }
}

// ---------------------------------------------------------------------------- CSV

/** RFC 4180 CSV: quoted fields, doubled quotes, line breaks inside quotes. */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  const body = text.replace(/^\uFEFF/, '');
  for (let i = 0; i < body.length; i++) {
    const c = body[i]!;
    if (quoted) {
      if (c === '"' && body[i + 1] === '"') { field += '"'; i++; }
      else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && body[i + 1] === '\n') i++;
      row.push(field); field = '';
      if (row.some((f) => f !== '')) rows.push(row);
      row = [];
    } else field += c;
  }
  row.push(field);
  if (row.some((f) => f !== '')) rows.push(row);
  return rows;
}

const cell = (v: string) => (/[",\r\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);

/** Read from the CSV that Chrome, Safari, Firefox, Bitwarden, 1Password and others export. */
export interface Imported { kind: Kind; name: string; data: Record<string, string>; secret: Record<string, string> }

export function fromCsv(text: string): Imported[] {
  const [head, ...rows] = parseCsv(text);
  if (!head) return [];
  const names = head.map((h) => h.trim().toLowerCase().replace(/\s+/g, '_'));
  const at = (row: string[], ...keys: string[]) => {
    for (const k of keys) {
      const i = names.indexOf(k);
      if (i >= 0 && row[i]?.trim()) return row[i]!.trim();
    }
    return '';
  };
  const out: Imported[] = [];
  for (const row of rows) {
    const url = at(row, 'url', 'login_uri', 'website', 'web_site', 'login_url');
    const notes = at(row, 'notes', 'note', 'extra', 'comments');
    const type = at(row, 'type').toLowerCase();
    const name = at(row, 'name', 'title') || hostOf(url) || 'Imported';
    if (type === 'note' || type === 'securenote' || (!url && !at(row, 'username', 'login_username') && !at(row, 'password', 'login_password') && notes)) {
      out.push({ kind: 'note', name, data: {}, secret: { text: notes } });
      continue;
    }
    const username = at(row, 'username', 'login_username', 'login_name', 'email');
    const password = at(row, 'password', 'login_password');
    const totp = at(row, 'otpauth', 'login_totp', 'totp', 'otp');
    if (!url && !username && !password) continue;
    out.push({
      kind: 'login', name,
      data: { url, username, ...(notes ? { notes } : {}) },
      secret: { password, totp },
    });
  }
  return out;
}

/** Bitwarden's CSV, which other password managers import too. Other kinds become secure notes. */
export function toCsv(items: Opened[]): string {
  const head = ['folder', 'favorite', 'type', 'name', 'notes', 'fields', 'reprompt', 'login_uri', 'login_username', 'login_password', 'login_totp'];
  const lines = [head.join(',')];
  for (const item of items) {
    const all = { ...item.data, ...item.plain };
    if (item.kind === 'login') {
      lines.push(['', '', 'login', item.name, all.notes ?? '', '', '0', all.url ?? '', all.username ?? '', all.password ?? '', all.totp ?? ''].map(cell).join(','));
    } else {
      const text = [
        ...FIELDS[item.kind].filter((f) => all[f.key]).map((f) => (f.key === 'text' ? all.text! : `${f.label}: ${all[f.key]}`)),
        all.notes ?? '',
      ].filter(Boolean).join('\n');
      lines.push(['', '', 'note', item.name, text, '', '0', '', '', '', ''].map(cell).join(','));
    }
  }
  return `${lines.join('\r\n')}\r\n`;
}

/** Save text as a file on the person's device. */
export function download(name: string, text: string, type = 'text/csv'): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
