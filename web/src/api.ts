/**
 * Talking to the Inbox API from the browser.
 *
 * The session cookie travels automatically. Every change also carries the session's CSRF token,
 * which the server checks so other websites can't act on the person's behalf. Errors arrive as
 * RFC 9457 problem details and are thrown as ApiError.
 */

import { answered, reach, Unreachable } from './reach';
import { BASE, HUB } from './router';

export function apiUrl(path: string): string {
  return `${BASE}/api/v1${path}`;
}

export interface FieldError { location: string; message: string }

export class ApiError extends Error {
  readonly status: number;
  readonly type: string;
  readonly detail: string | undefined;
  readonly errors: FieldError[];

  constructor(status: number, body: Record<string, unknown> | null) {
    super(String(body?.title ?? `Request failed (${status})`));
    this.status = status;
    this.type = String(body?.type ?? '');
    this.detail = typeof body?.detail === 'string' ? body.detail : undefined;
    this.errors = Array.isArray(body?.errors) ? (body.errors as FieldError[]) : [];
  }

  get summary(): string {
    if (this.errors.length) return this.errors.map((e) => e.message.replace(/^value is not a valid email address: /, '')).join(' ');
    return this.detail ? `${this.message}. ${this.detail}` : this.message;
  }
}

let csrfToken: string | null = null;
let onSignedOut: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

export function onSessionEnded(handler: () => void): void {
  onSignedOut = handler;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';

async function handle<T>(response: Response, path: string): Promise<T> {
  if (response.status === 204) return undefined as T;
  const text = await response.text().catch(() => { throw new Unreachable(); }); // cut off part way
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    // Something other than Inbox answered (a sign-in page in front of it, say).
    if (response.ok) throw new ApiError(response.status, { title: "That answer didn't come from Inbox", detail: 'Reload the page and try again.' });
  }
  if (!response.ok) {
    const problem = (data && typeof data === 'object' ? data : null) as Record<string, unknown> | null;
    if (response.status === 401 && HUB) location.reload();
    else if (response.status === 401 && !path.startsWith('/auth/')) onSignedOut?.();
    throw new ApiError(response.status, problem);
  }
  return data as T;
}

export async function api<T>(path: string, method: Method = 'GET', body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;
  const response = await reach(apiUrl(path), {
    method, headers, credentials: 'same-origin', body: body === undefined ? undefined : JSON.stringify(body),
  });
  return handle<T>(response, path);
}

export async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append('file', file, file.name);
  const response = await reach(apiUrl(path), {
    method: 'POST', credentials: 'same-origin', body: form,
    headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {},
  });
  return handle<T>(response, path);
}

// ---------------------------------------------------------------------------- shapes

export type Role = 'owner' | 'user';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  active?: boolean;
  signs_in_with?: 'password' | 'studiohub';
  created_at: string;
  last_login_at: string | null;
  mailbox?: { id: string; address: string; status: MailboxStatus } | null;
  /** Invited, and hasn't chosen a password yet. */
  invited?: boolean;
  recovery_email?: string;
  two_step?: boolean;
}

export interface Session {
  user: User;
  csrf_token: string;
  mailbox: { id: string; address: string; status: MailboxStatus } | null;
}

/** An address nobody uses any more but that can't be given to anyone yet. */
export interface RemovedAddress {
  address: string;
  /** mailbox: freeing it deletes its mail. alias: another address of a removed mailbox. invited: kept
   * for someone who hasn't accepted. */
  kind: 'mailbox' | 'alias' | 'invited';
  name: string;
  mailbox: string | null;
  mailbox_id: string | null;
  status: 'forwarding' | 'disabled' | 'invited';
  until: string | null;
  used_bytes: number | null;
}

export interface AuthStatus { setup_required: boolean; hub?: boolean; user: Session | null }

export type MailboxStatus = 'active' | 'disabled' | 'forwarding';

export interface Mailbox {
  id: string;
  kind: 'person' | 'shared';
  address: string;
  local_part: string;
  domain_id: string | null;
  domain: string;
  name: string;
  status: MailboxStatus;
  quota_gb: number;
  used_bytes: number | null;
  person: { id: string; name: string; email: string; active: boolean } | null;
  members: Array<{ id: string; name: string; email: string }>;
  aliases: string[];
  forward_to: string | null;
  /** Where its person forwards mail (`all`: all of it, rather than what a rule picks). */
  forwards: Array<{ to: string; all: boolean }>;
  delete_after: string | null;
  devices: number;
  ready: boolean;
  /** How many domains and addresses its person can add themselves (My settings → Addresses). */
  own_domains_max: number;
  own_addresses_max: number;
  created_at: string;
}

/** `path` is the mail server's name ("Inbox/Archive", what rules use); `label` is the same in the
 * names people see ("Inbox › Archive"); `depth` is how far in (0 at the top). Listed as a tree:
 * each folder straight after the one it's inside. */
export interface Folder {
  id: string; name: string; role: string | null; parent_id: string | null;
  path: string; label: string; depth: number; total: number; unread: number;
}

export const LABEL_COLOURS = ['grey', 'red', 'orange', 'yellow', 'green', 'teal', 'blue', 'purple', 'pink'] as const;
export type LabelColour = (typeof LABEL_COLOURS)[number];
export interface Label { id: string; name: string; colour: LabelColour }

export interface MyBox {
  id: string; address: string; name: string; shared: boolean; folders: Folder[]; labels: Label[];
  /** Every address it can send From: its own first, then its aliases on any domain. */
  addresses: string[];
  /** The name people see on mail from each address (changed in My settings → Names). */
  sender_names?: Record<string, string>;
}

/** A domain the business receives mail for (docs/Domains-Design.md). */
export interface Domain {
  id: string;
  name: string;
  /** The primary: new people's addresses. Under StudioHub, the hub's. */
  default: boolean;
  catch_all: { mailbox_id: string; address: string; name: string } | null;
  used_by: number;
  /** The person who added it as their own; null for the business's. */
  added_by: { id: string; name: string } | null;
  created_at: string;
}

/** My settings → Addresses: what I have, and what more I can add. */
export interface MyAddresses {
  mailbox_id: string;
  address: string;
  other_addresses: string[];
  added: string[];
  domains: Domain[];
  business_domains: string[];
  limits: { domains: number; addresses: number };
  used: { domains: number; addresses: number };
}

export interface DomainList { data: Domain[]; primary_from_hub: boolean; mail_host: string }

export interface EmailAddress { name: string | null; email: string }

export interface Summary {
  id: string;
  thread_id: string;
  folders: string[];
  from: EmailAddress[];
  to: EmailAddress[];
  cc: EmailAddress[];
  subject: string;
  preview: string;
  received_at: string;
  size: number;
  attachments: boolean;
  seen: boolean;
  flagged: boolean;
  answered: boolean;
  draft: boolean;
  /** Label ids. */
  labels: string[];
}

export interface MessagePage { data: Summary[]; total: number; position: number }

export interface Attachment { name: string; type: string; size: number; blob_id: string; url: string; inline: boolean }

export interface MessageDetail extends Omit<Summary, 'attachments'> {
  reply_to: EmailAddress[];
  bcc: EmailAddress[];
  sent_at: string | null;
  message_id: string | null;
  html: string;
  text: string;
  remote_held: boolean;
  /** It carries a calendar invitation (or an answer to one). */
  invitation: boolean;
  attachments: Attachment[];
  /** Only I can read my mail: the browser decrypts this part (crypto/). */
  encrypted?: { url: string };
}

export interface Uploaded { blob_id: string; name: string; type: string; size: number }

export interface DraftBody {
  to: EmailAddress[];
  cc: EmailAddress[];
  bcc: EmailAddress[];
  subject: string;
  html: string;
  attachments: Array<{ blob_id: string; name: string; type: string }>;
  in_reply_to?: string | null;
  forward_of?: string | null;
  draft_id?: string | null;
  /** This save's own name, and those of earlier saves that got no answer: whichever were made are replaced. */
  save_id?: string;
  lost_saves?: string[];
  /** One name for the message from when it's begun until it's sent: each save takes the last one's place. */
  writing_id?: string;
  save_number?: number;
  /** This message's own name for sending: with `send_again`, one that already went isn't sent twice. */
  send_id?: string;
  send_again?: boolean;
  /** One of the mailbox's addresses (MyBox.addresses). Empty: its own address. */
  from_address?: string | null;
}

export interface AttentionItem { key: string; text: string; link: string; level: 'high' | 'normal' }

export interface ServerStatus {
  managed: boolean;
  running: boolean | null;
  restarts: number;
  configured: boolean;
  problem: string;
  hostname: string;
  queue: number | null;
  answering?: boolean;
}

export interface AllSettings {
  business: { name: string };
  mail: { domain: string; from_hub: boolean };
  relay: { host: string; port: number; security: 'starttls' | 'tls' | 'none'; username: string; password_set: boolean; from_hub: boolean };
  mailboxes: { default_quota_gb: number; forward_days: number; phones: boolean };
  dns: { cloudflare_token_set: boolean };
  server: { hostname: string; ip: string; hub: boolean; ports: { smtp: number; imaps: number; submission: number; submissions: number } };
  attention: AttentionItem[];
  mail_server: ServerStatus;
  branding: Branding;
}

export interface BrandAddress { line1: string; line2: string; city: string; region: string; postcode: string; country: string }
export interface Branding {
  from_hub: boolean; logo: string; logo_dark: string; accent: string; default_accent: string; email_footer: string;
  trading_name: string; address: BrandAddress; shown_name: string;
  /** Emails always go out dark (Email designs). */
  emails_dark: boolean;
  terms_url: string; privacy_url: string; site_url: string; website_folder: string;
}

export interface DnsRecord {
  type: string; name: string; value: string; priority: number | null; port: number | null;
  why: string; ok: boolean; found: string[]; advice_only?: boolean;
}

export interface Rule {
  field: 'from' | 'to' | 'subject'; contains: string; action: 'move' | 'read' | 'star' | 'delete' | 'label' | 'forward';
  /** For move: the folder's path ("Inbox/Archive"). */
  folder: string;
  /** For label: the label's id. */
  label: string;
  /** For forward: the address a copy goes to. */
  to: string;
  stop: boolean;
}
/** All mail, to another address (`keep`: a copy stays here). */
export interface Forwarding { enabled: boolean; to: string; keep: boolean }
export interface OutOfOffice { enabled: boolean; subject: string; message: string; start: string | null; end: string | null }
export interface ServerSettings {
  username: string;
  incoming: { protocol: string; host: string; port: number; security: string };
  outgoing: { protocol: string; host: string; port: number; security: string };
  outgoing_alt: { protocol: string; host: string; port: number; security: string };
  files: string;
  calendars: string;
  contacts: string;
}
export interface Prefs { signature: string; /** For addresses that don't have the usual one; "": none. */ signatures: Record<string, string>; out_of_office: OutOfOffice; rules: Rule[]; forwarding: Forwarding; address: string; server: ServerSettings }

export interface Device { id: string; label: string; kind: string; created_at: string }
export interface NewDevice extends Device {
  password: string; address: string; server: ServerSettings; setup_url: string; profile_url: string; qr_svg: string;
}

export interface Export {
  id: string; mailbox_id: string | null; address: string; status: 'queued' | 'running' | 'done' | 'failed';
  size: number | null; error: string; created_at: string; finished_at: string | null; download: string | null;
}

// ---------------------------------------------------------------------------- formatting

export function who(list: EmailAddress[]): string {
  return list.map((a) => a.name || a.email).join(', ');
}

export function sizeText(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

export function when(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  if (date.getFullYear() === now.getFullYear()) return date.toLocaleDateString([], { day: 'numeric', month: 'short' });
  return date.toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });
}

// ---------------------------------------------------------------------------- calendar

export interface Calendar {
  id: string;
  name: string;
  colour: string;
  default: boolean;
  visible: boolean;
  can_write: boolean;
  can_share: boolean;
  can_delete: boolean;
  /** Whose it is, for calendars that aren't the person's own: a team or a person. */
  owner: string | null;
  team: boolean;
  read_only_reason: string | null;
  /** Bookings keeps it (its appointments and classes): read-only here. */
  from_bookings?: boolean;
}

export type AttendeeStatus = 'accepted' | 'tentative' | 'declined' | 'needs-action';
export interface Attendee { email: string; name: string; status: AttendeeStatus; organiser: boolean; me: boolean }
export interface Person { email: string; name: string; team?: boolean }
export interface Busy { start: string; end: string; tentative: boolean }

export type Frequency = 'daily' | 'weekly' | 'monthly' | 'yearly';
export interface Repeat { frequency: Frequency; interval: number; days: string[]; until: string | null; count: number | null }

export interface CalendarEvent {
  id: string;
  series_id: string;
  uid: string | null;
  repeating: boolean;
  calendar_id: string | null;
  title: string;
  /** Local to the viewer: "2026-12-21T10:00". */
  start: string;
  end: string;
  all_day: boolean;
  time_zone: string | null;
  location: string;
  video: string;
  notes: string;
  repeat: Repeat | null;
  reminders: number[];
  attendees: Attendee[];
  organiser: string | null;
  /** Someone else's invitation, with the person's own answer. */
  invitation: boolean;
  my_status: AttendeeStatus | null;
  free?: boolean;
  cancelled?: boolean;
  from_bookings?: boolean;
}

export interface Invitation {
  method: 'request' | 'reply' | 'cancel' | string;
  event: CalendarEvent;
  event_id: string | null;
  my_status: AttendeeStatus | null;
}

export interface EventBody {
  calendar_id: string;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  time_zone: string;
  location: string;
  video: string;
  notes: string;
  repeat: Repeat | null;
  reminders: number[];
  attendees: Array<{ email: string; name: string }>;
}

/** The browser's time zone, which events are shown in. */
export const TZ: string = (() => {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch { return 'UTC'; }
})();

// ---------------------------------------------------------------------------- files

export interface Space { id: string; name: string; kind: 'mine' | 'team' | 'shared'; can_write: boolean }
export interface Spaces { data: Space[]; storage: { used: number; limit: number } | null; max_upload: number }
export interface FolderRef { id: string; parent: string; name: string }
export interface FileNode {
  id: string;
  parent: string;
  name: string;
  folder: boolean;
  size: number | null;
  type: string | null;
  modified: string | null;
  can_change: boolean;
  /** Where it is, for search results; who it's from, in Shared with me. */
  where?: string;
  /** Shared with people here. */
  shared?: boolean;
  /** Anyone with the link can open it. */
  link?: boolean;
}
export interface FilePage { path: Array<{ id: string; name: string }>; data: FileNode[]; total: number; position: number }

/** Uploads a file with its progress (0–1) as it goes. On a clash the server answers 409. */
export function uploadFile(fields: Record<string, string>, file: File, onProgress: (done: number) => void): Promise<FileNode> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    Object.entries(fields).forEach(([k, v]) => form.append(k, v));
    form.append('file', file, file.name);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', apiUrl('/files/upload'));
    xhr.withCredentials = true;
    if (csrfToken) xhr.setRequestHeader('X-CSRF-Token', csrfToken);
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let body: Record<string, unknown> | null = null;
      try { body = JSON.parse(xhr.responseText) as Record<string, unknown>; } catch { body = null; }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as unknown as FileNode);
      else reject(new ApiError(xhr.status, body));
    };
    xhr.onerror = () => { answered(false); reject(new Unreachable()); };
    xhr.send(form);
  });
}

export function filesUrl(path: string): string {
  return apiUrl(path);
}

/** A contact in a mailbox's address book (contacts.py). Cards made on a phone can have more
 * addresses and phone numbers: `email` is the first, which Inbox shows and changes. */
export interface Contact { id: string; name: string; email: string; emails: string[]; phones: string[] }
