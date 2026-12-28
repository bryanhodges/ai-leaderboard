const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const page = readFileSync(join(__dirname, '..', 'index.html'), 'utf8');
const script = page.match(/<script id="lb-tracking">([\s\S]*?)<\/script>/);
const LB = {};
vm.runInNewContext(script[1], { LB });
const { drops, parse, priced, save, series } = LB.tracking;
const day = '2026-12-24';
const next = '2026-12-25';
const pair = (price_in, price_out) => ({ id: 'example', price_in, price_out });

test('saved thresholds apply independently to either rate, including decimal boundaries', () => {
  const saved = save(pair(0.3, 2), day, 10);
  assert.deepEqual([...drops(saved, pair(0.27, 1.81), next)], ['price_in']);
  assert.deepEqual([...drops(saved, pair(0.271, 1.8), next)], ['price_out']);
  assert.equal(drops(saved, pair(0.25, 0), next).length, 2);
  assert.equal(drops(saved, pair(0.27, 1.81), '2026-12-23').length, 0);
});

test('same-day corrections, acknowledgement, opt-out and zero rates', () => {
  const saved = save(pair(0, 1), day);
  const quote = pair(0, 0.99);
  assert.deepEqual([...drops(saved, quote, day)], ['price_out']);
  assert.equal(drops(save(quote, day), quote, next).length, 0);
  assert.equal(drops(save(pair(1, 1), day, -1), quote, next).length, 0);
});

test('missing or invalid quotes do not create a baseline or a drop', () => {
  const saved = save(pair(1, 3), day);
  for (const bad of [null, undefined, '', false, Infinity, NaN, -1, '0']) {
    assert.ok(!priced(save(pair(bad, 1), day)));
    assert.equal(drops(saved, pair(0, bad), next).length, 0);
  }
  assert.equal(drops(save({id:'example'}, day), pair(1, 1), next).length, 0);
  assert.equal(drops(saved, undefined, next).length, 0);
});

test('unverified live quotes cannot start tracking or trigger a drop', () => {
  const saved = save(pair(1, 3), day);
  for (const status of ['unverified','conflict','stale']) {
    const row = { ...pair(0.5, 1), quote: { status } };
    assert.ok(!priced(save(row, next)));
    assert.equal(drops(saved, row, next).length, 0);
  }
  assert.equal(drops(saved, { ...pair(0.5, 1), quote: { status:'verified' } }, next).length, 2);
});

test('storage round trip keeps baselines, skips malformed records and deduplicates IDs', () => {
  for (const malformed of [null, 'x', '{}', '[null, {}, 3, {"id":"bad","threshold":1}]']) {
    assert.equal(parse(malformed).size, 0);
  }
  const saved = save(pair(0.02475, 1.2505), day, 20);
  assert.equal(parse(JSON.stringify([{...saved, date:'2026-02-31'}])).size, 0);
  const stored = parse(JSON.stringify([save(pair(1, 2), day), saved]));
  assert.equal(stored.size, 1);
  assert.deepEqual(stored.get(saved.id), saved);
});

test('price chart sorts dates, retains real zeroes and leaves a gap for missing data', () => {
  const days = {
    [next]: { x: pair(0, 2) }, [day]: { y: pair(0, 0) },
    '2026-12-23': { x: pair(1, 0) }, '2026-12-22': { x: pair(null, 2) }
  };
  const points = series(days, 'x');
  assert.equal(points.length, 2);
  assert.equal(points[0].date, '2026-12-23');
  assert.equal(points[1].time - points[0].time, 2 * 86400000);
  assert.equal(series(undefined, 'x').length, 0);
});
