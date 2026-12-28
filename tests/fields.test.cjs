const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const page = readFileSync(join(__dirname, '..', 'index.html'), 'utf8');
const script = page.match(/<script id="lb-fields">([\s\S]*?)<\/script>/);
const LB = {};
vm.runInNewContext(script[1], { LB });
const { percent, solvedCost, uptime } = LB.fields;

test('cost per solve includes failed attempts, with no division by zero', () => {
  assert.equal(solvedCost(5, 25), 20);
  assert.equal(solvedCost(0, 10), 0);
  assert.equal(solvedCost(10, 0), null);
  assert.equal(solvedCost(null, 10), null);
  assert.equal(solvedCost(7, null), null);
});

test('provider range excludes unknown observations and preserves zero', () => {
  const snapshot = (...values) => ({routes: values.map(uptime => ({uptime}))});
  assert.equal(uptime(), '—');
  assert.equal(uptime(snapshot(null, undefined)), '—');
  assert.equal(uptime(snapshot(99.129, null, 99.129)), '99.13%');
  assert.equal(uptime(snapshot(100, 0, 98)), '0% – 100%');
  assert.equal(percent(0), '0%');
  assert.equal(percent(null), '—');
});
