const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

// Exercise the exact rules shipped in the dashboard, without a browser or npm install.
const page = readFileSync(join(__dirname, '..', 'index.html'), 'utf8');
const script = page.match(/<script id="lb-decisions">([\s\S]*?)<\/script>/);
assert.ok(script, 'missing lb-decisions script in index.html');
const LB = {};
vm.runInNewContext(script[1], { LB, URLSearchParams });
const { monthly, shortlist, close, preview, parse, hash } = LB.decisions;

const workload = { job: 'qa', input: 50, output: 10, budget: 300, open: false };
const offer = (id, score, price, coverage = 100) => ({
  id, score, job: 'qa', price_in: price, price_out: 0, coverage, open_weights: 'Closed',
});
const jobs = [
  offer('leader', 99, 16), offer('pick', 95, 6), offer('cheaper', 90, 4),
  { ...offer('free', 60, 0), open_weights: 'Open' }, offer('unknown', 100, null),
  { ...offer('wrong-job', 100, 1), job: 'data' },
];
const ids = rows => Array.from(rows, r => r.id);

test('price uses both token counts, rounds to cents and distinguishes free from missing', () => {
  assert.equal(monthly({ price_in: 0.28, price_out: 1.13 }, 50, 10), 25.30);
  assert.equal(monthly(offer('a', 80, 1.005), 1, 0), 1.01);
  assert.equal(monthly(offer('free', 80, 0), 50, 10), 0);
  assert.equal(monthly({ price_in: 0 }, 50, 0), null);
  assert.equal(monthly(offer('a', 80, 1), -1, 0), null);
});

test('shortlist respects the job, exact budget, quality and open-weights filter', () => {
  const result = shortlist(jobs, workload);
  assert.equal(result.count, 4);
  assert.deepEqual(ids(result.choices), ['pick', 'leader', 'cheaper']);
  assert.deepEqual(ids(result.unpriced), ['unknown']);
  assert.equal(result.cheapest.id, 'free');
  assert.equal(shortlist(jobs, { ...workload, budget: 299.99 }).pick.id, 'cheaper');
  assert.deepEqual(ids(shortlist(jobs, { ...workload, open: true }).choices), ['free']);
});

test('shortlist has no duplicate picks or false recommendations at budget extremes', () => {
  assert.deepEqual(ids(shortlist(jobs, { ...workload, budget: 800 }).choices), ['leader', 'pick']);
  assert.equal(shortlist(jobs, { ...workload, budget: 0 }).pick.id, 'free');
  const over = shortlist(jobs.slice(0, 3), { ...workload, budget: 0 });
  assert.equal(over.pick, undefined);
  assert.deepEqual(ids(over.choices), ['cheaper', 'leader']);
  assert.equal(shortlist([offer('unknown', 90, null)], workload).choices.length, 0);
});

test('score ties favor lower cost, higher coverage, then stable ID', () => {
  const ties = [offer('premium', 90, 5), offer('partial', 90, 4, 60), offer('b', 90, 4), offer('a', 90, 4)];
  assert.equal(shortlist(ties, workload).pick.id, 'a');
});

const rule = { z: 1.96, max_margin: 12, min_cover: 0.75, min_boards: 2 };
const part = (metric, value, default_weight, extra = {}) => ({
  metric, value, default_weight, se: 1, status: value === null ? 'missing' : 'measured', ...extra });
const model = (id, ...parts) => ({ id, model: id, breakdowns: { coding: { parts } } });

test('a gap inside the margin of the difference is too close to call', () => {
  assert.equal(close({ score: 88, margin: 3 }, { score: 84, margin: 3 }), true);
  assert.equal(close({ score: 88, margin: 3 }, { score: 83, margin: 3 }), false);
  assert.equal(close({ score: 88, margin: 3 }, { score: 88 }), false);
  assert.equal(close(undefined, { score: 88, margin: 3 }), false);
});

test('custom weights count measured boards only and follow the published ranking rule', () => {
  const rows = [model('a', part('x', 100, 50), part('y', 60, 30), part('z', null, 20, { gap_sd: 5 }),
                      part('old', null, 0, { status: 'stale' }))];
  const [base] = preview(rows, 'coding', {}, rule);
  assert.equal(base.preview, 85); // z adds nothing: its weight moves to x and y
  assert.equal(base.measured, 80);
  assert.ok(Math.abs(base.preview_se - Math.hypot(5 / 8, 3 / 8, 1)) < 1e-9); // the gap widens the margin
  assert.equal(preview(rows, 'coding', { x: 10, y: 30, z: 0 }, rule)[0].preview, 70);
  assert.equal(preview(rows, 'coding', { x: 10, y: 10, z: 20 }, rule).length, 0); // half the weight is missing
  assert.equal(preview(rows, 'coding', { x: 10, y: 0, z: 1 }, rule).length, 0); // one board of the two that count
  assert.equal(preview(rows, 'coding', { x: 10, y: 0, z: 0 }, rule)[0].preview, 100); // only one board counts
  assert.equal(preview(rows, 'coding', { z: 40 }, { ...rule, min_cover: 0.5, max_margin: 1 }).length, 0);
  assert.equal(rows[0].preview, undefined);
});

test('tie bands use the group leader, avoiding a chain of near ties', () => {
  const rows = [90, 89.6, 90.4, 89.6].map((score, i) => model(String(i), part('x', score, 100)));
  const ranks = tie => Array.from(preview(rows, 'coding', {}, rule, tie), r => r.preview_rank);
  assert.deepEqual(ranks(0.4), [1, 1, 3, 3]);
  assert.deepEqual(ranks(0), [1, 2, 3, 3]);
  assert.deepEqual(ranks('margin'), [1, 1, 1, 1]);
});

test('untouched weights reproduce every published score, margin and rank', () => {
  const { rows, meta } = JSON.parse(readFileSync(join(__dirname, '..', 'out', 'models.json'), 'utf8'));
  const published = meta.find(m => m.label === 'Ranking rule').value;
  for (const key of ['overall', 'coding', 'reasoning']) {
    const expected = rows.filter(r => r[key + '_rank'] !== null).sort((a, b) => a[key + '_pos'] - b[key + '_pos']);
    const got = preview(rows, key, {}, published);
    assert.ok(expected.length > 5);
    assert.deepEqual(ids(got), ids(expected), key);
    got.forEach((r, i) => {
      assert.equal(r.preview_rank, expected[i][key + '_rank'], key + ' ' + r.id);
      assert.ok(Math.abs(r.preview - expected[i][key]) < 0.051, key + ' ' + r.id);
      assert.ok(Math.abs(r.preview_margin - expected[i][key + '_margin']) < 0.051, key + ' ' + r.id);
      assert.equal(r.measured, expected[i][key + '_cover']);
    });
  }
});

test('share links round-trip selections, cap unique IDs and discard invalid amounts', () => {
  const state = { ...workload, job: 'data', input: 0.5, output: 0, budget: 0, open: true, ids: ['a+b', 'lab/x & y'] };
  const parsed = parse(hash('compare', state));
  assert.deepEqual({ ...parsed, ids: [...parsed.ids] }, { view: 'compare', ...state });
  assert.equal(parse(hash('finder', state)).ids.length, 0);
  const bad = parse('#compare?in=-1&out=NaN&budget=1e50&model=a&model=a&model=&model=b&model=c&model=d&model=e');
  assert.deepEqual({ ...bad, ids: [...bad.ids] }, { view: 'compare', ...workload, ids: ['a', 'b', 'c', 'd'] });
  assert.equal(parse('').view, 'overall');
});
