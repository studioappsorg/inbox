// Getting an answer when the connection comes and goes (src/reach.ts).
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { reach, reachable, Unreachable } from '../src/reach';

const real = globalThis.fetch;
afterEach(() => { globalThis.fetch = real; });

/** Each call to fetch takes the next of these: an answer, or an error to throw. */
function answers(...list: Array<Response | Error>): () => number {
  let calls = 0;
  globalThis.fetch = (async () => {
    const next = list[calls++];
    if (!next || next instanceof Error) throw next ?? new TypeError('Failed to fetch');
    return next;
  }) as typeof fetch;
  return () => calls;
}
const lost = () => new TypeError('Failed to fetch');
const SOON = [1, 1];

test('reading is tried again, and a blip is never noticed', async () => {
  const calls = answers(lost(), new Response('', { status: 502 }), new Response('{}'));
  assert.equal((await reach('/x', {}, SOON)).status, 200);
  assert.equal(calls(), 3);
  assert.equal(reachable(), true);
});

test('no answer at all is Unreachable, until there is one', async () => {
  answers(lost(), lost(), lost());
  await assert.rejects(reach('/x', {}, SOON), Unreachable);
  assert.equal(reachable(), false);
  answers(new Response('{}'));
  await reach('/x', {}, SOON);
  assert.equal(reachable(), true);
});

test('a change is never sent twice', async () => {
  const calls = answers(lost(), new Response('{}'));
  await assert.rejects(reach('/send', { method: 'POST' }, SOON), Unreachable);
  assert.equal(calls(), 1);
});

test("Inbox's own answers come back as they are, problems too", async () => {
  const calls = answers(new Response('{}', { status: 502, headers: { 'content-type': 'application/problem+json' } }));
  assert.equal((await reach('/x', {}, SOON)).status, 502);
  assert.equal(calls(), 1);
});
