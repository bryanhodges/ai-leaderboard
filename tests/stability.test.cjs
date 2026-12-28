const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const page = readFileSync(join(__dirname, '..', 'index.html'), 'utf8');
const LB = {};
vm.runInNewContext(page.match(/<script id="lb-stability">([\s\S]*?)<\/script>/)[1], { LB });
const { dependency, retention, warning, outcomes } = LB.stability;

test('publisher warnings describe only the displayed models and the selected ranking', () => {
  const allLost = {eligible:0, total:2, lost_publishers:['arc','lb']};
  const partial = {eligible:1, total:2, lost_publishers:['arc']};
  const model = stability => ({ breakdowns:{ reasoning:{ tier:'supported', stability } } });
  assert.equal(dependency(allLost), 'Needs ARC + LiveBench');
  assert.equal(dependency(partial), 'Needs ARC');
  assert.match(retention(allLost), /0 of 2/);
  assert.match(warning([model(allLost),model(partial)], 'reasoning'), /1 of 2 models/);
  assert.match(warning([model(allLost)], 'reasoning'), /This model/);
  assert.equal(warning([model(allLost)], 'coding'), '');
  assert.equal(warning([model(partial)], 'reasoning'), '');
  assert.equal(warning([model({eligible:0,total:0})], 'reasoning'), '');
  assert.equal(warning([], 'reasoning'), '');
});

test('the audit separates lost rankings and missing estimates from comparable tests', () => {
  assert.equal(outcomes({attempted:228, lost:44, trials:184, skipped:0}),
    '228 tests · 44 lost eligibility · 184 comparable');
  assert.match(outcomes({attempted:3, lost:1, trials:1, skipped:1}), /1 without an estimate/);
  assert.equal(outcomes({trials:3}), '');
});
