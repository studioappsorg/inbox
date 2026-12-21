// My Vault's encryption (src/vault/core.ts).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  CantOpen, generatePassword, newItemId, newRecoveryCode, newVault, strength, tidyRecoveryCode, unlock,
  unlockWithRecoveryCode, type LockedKeys,
} from '../src/vault/core';

const PASSPHRASE = 'correct horse battery staple';

test('a new vault opens with its passphrase and its recovery code, and nothing else', async () => {
  const { keys, recoveryCode, vault } = await newVault(PASSPHRASE);
  assert.equal(keys.kdf.name, 'argon2id');
  assert.match(keys.by_passphrase, /^v1\.[\w-]+\.[\w-]+$/);
  const id = newItemId();
  const sealed = await vault.lockSecrets(id, { password: 'Gate-code-7730' });
  assert.ok(!sealed.includes('Gate'));

  const again = await unlock(PASSPHRASE, keys);
  assert.deepEqual(await again.openSecrets(id, sealed), { password: 'Gate-code-7730' });
  await assert.rejects(unlock('wrong horse battery staple', keys), CantOpen);

  const recovered = await unlockWithRecoveryCode(recoveryCode.toLowerCase().replace(/-/g, ' '), keys);
  assert.deepEqual(await recovered.openSecrets(id, sealed), { password: 'Gate-code-7730' });
  await assert.rejects(unlockWithRecoveryCode(newRecoveryCode(), keys), CantOpen);
});

test("a new passphrase opens the same vault; the old one doesn't; the recovery code still does", async () => {
  const { keys, recoveryCode, vault } = await newVault(PASSPHRASE);
  const id = newItemId();
  const sealed = await vault.lockSecrets(id, { pin: '4321' });
  const changed: LockedKeys = await vault.relock('a whole new passphrase, longer', keys);
  assert.equal(changed.by_recovery, keys.by_recovery);
  await assert.rejects(unlock(PASSPHRASE, changed), CantOpen);
  assert.deepEqual(await (await unlock('a whole new passphrase, longer', changed)).openSecrets(id, sealed), { pin: '4321' });
  assert.deepEqual(await (await unlockWithRecoveryCode(recoveryCode, changed)).openSecrets(id, sealed), { pin: '4321' });
});

test("an item's secrets are bound to it: moved to another item, or changed, they don't open", async () => {
  const { vault } = await newVault(PASSPHRASE);
  const a = newItemId();
  const sealed = await vault.lockSecrets(a, { password: 'x' });
  await assert.rejects(vault.openSecrets(newItemId(), sealed), CantOpen);
  const parts = sealed.split('.');
  const flipped = parts[2]!.startsWith('A') ? `B${parts[2]!.slice(1)}` : `A${parts[2]!.slice(1)}`;
  await assert.rejects(vault.openSecrets(a, `${parts[0]}.${parts[1]}.${flipped}`), CantOpen);
  await assert.rejects(vault.openSecrets(a, `v9.${parts[1]}.${parts[2]}`), CantOpen);
});

test('the format the server and other implementations read (a fixed example opens)', async () => {
  const example = JSON.parse(readFileSync('test/vault-example.json', 'utf8'));
  const opened = await unlock(example.passphrase, example.keys);
  assert.deepEqual(await opened.openSecrets(example.item.id, example.item.secrets), example.item.plain);
  const byCode = await unlockWithRecoveryCode(example.recovery_code, example.keys);
  assert.deepEqual(await byCode.openSecrets(example.item.id, example.item.secrets), example.item.plain);
});

test('recovery codes, passwords and strength', () => {
  const code = newRecoveryCode();
  assert.match(code, /^[A-HJ-NP-Z2-9]{5}(-[A-HJ-NP-Z2-9]{5}){4}$/);
  assert.equal(tidyRecoveryCode(code.toLowerCase().replace(/-/g, '')), code);
  assert.equal(tidyRecoveryCode('too short'), null);
  const password = generatePassword(24);
  assert.equal(password.length, 24);
  assert.equal(generatePassword(30, false).replace(/[A-Za-z0-9]/g, ''), '');
  assert.ok(strength('password').score <= 1);
  assert.equal(strength('Gq7#vR2!mX9$kT4&pW').score, 4);
});
