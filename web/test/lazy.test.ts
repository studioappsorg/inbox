// Parts of the app fetched when needed (src/lazy.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { lazy, NeedsReload } from '../src/lazy';
import { Unreachable } from '../src/reach';

console.error = () => undefined;
const yes = async () => true;
const no = async () => false;

/** Fails this many times, then loads. */
function failing(times: number) {
  const seen = { calls: 0 };
  return { seen, get: async () => { if (seen.calls++ < times) throw new TypeError('Failed to fetch dynamically imported module'); return 'code'; } };
}

test('a blip is tried again, and what loaded is kept', async () => {
  const { seen, get } = failing(1);
  const part = lazy(get, yes, [1, 1]);
  assert.deepEqual(await Promise.all([part(), part()]), ['code', 'code']);
  assert.equal(await part(), 'code');
  assert.equal(seen.calls, 2);
});

test('a failure is not kept: the next use tries afresh', async () => {
  const { get } = failing(3);
  const part = lazy(get, no, [1, 1]);
  await assert.rejects(part(), Unreachable);
  assert.equal(await part(), 'code');
});

test('Inbox answers but the file is gone: reload', async () => {
  await assert.rejects(lazy(failing(9).get, yes, [1])(), NeedsReload);
});
