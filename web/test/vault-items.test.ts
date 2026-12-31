// My Vault's items (src/vault/items.ts): only the name and kind can be read once locked.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { newItemId, newVault } from '../src/vault/core';
import { fromCsv, isOlder, lockItem, openItem, subtitle, toCsv, type Opened } from '../src/vault/items';

const login = (): Opened => ({
  id: newItemId(), kind: 'login', name: 'Supplier portal',
  fields: { url: 'https://portal.example', username: 'olive@acme.example', password: 'Swan-7730', notes: 'Ask for Kim' },
});

test('locked, nothing but the name and kind can be read; opened, it is all there', async () => {
  const { vault } = await newVault('correct horse battery staple');
  const item = login();
  const locked = await lockItem(vault, item);
  assert.deepEqual([locked.name, locked.kind, locked.data], ['Supplier portal', 'login', {}]);
  const sent = JSON.stringify(locked);
  for (const secret of Object.values(item.fields)) assert.ok(!sent.includes(secret), secret);
  assert.deepEqual(await openItem(vault, { ...locked, id: item.id }), item);
});

test('an item from before 0.46.0 opens, and locks whole', async () => {
  const { vault } = await newVault('correct horse battery staple');
  const id = newItemId();
  const old = {
    id, kind: 'card' as const, name: 'Work card', data: { cardholder: 'O Owner', expiry: '04/29', last4: '1111', notes_hidden: '1' },
    secrets: await vault.lockSecrets(id, { number: '4111 1111 1111 1111', notes: 'In the safe' }),
  };
  assert.ok(isOlder(old));
  const opened = await openItem(vault, old);
  assert.deepEqual(opened.fields, { cardholder: 'O Owner', expiry: '04/29', number: '4111 1111 1111 1111', notes: 'In the safe' });
  assert.equal(subtitle(opened), '•••• 1111');
  const locked = { ...(await lockItem(vault, opened)), id };
  assert.ok(!isOlder(locked));
  assert.deepEqual(await openItem(vault, locked), opened);
});

test('out as CSV and back in, nothing is lost', () => {
  const item = login();
  const [back] = fromCsv(toCsv([item]));
  assert.equal(back!.name, item.name);
  assert.deepEqual(Object.fromEntries(Object.entries(back!.fields).filter(([, v]) => v)), item.fields);
});
