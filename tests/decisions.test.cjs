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
const { monthly, shortlist, preview, parse, hash } = LB.decisions;

const workload = { job: 'qa', input: 50, output: 10, budget: 300, open: false };
const offer = (id, score, price, coverage = 100) => ({
  id, score, job: 'qa', price_in: price, price_out: 0, coverage, open_weights: 'Closed',
  quote_status: 'verified', breakdown: { confidence: { level: 'Moderate' } },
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

test('finder withholds provisional results and missing, conflicting or stale price evidence', () => {
  const blocked = ['conflict','unverified','stale',null,undefined].map((quote_status,i) => ({
    ...offer('quote-' + i,99,1), quote_status,
  }));
  blocked.push({...offer('limited',100,1), breakdown:{confidence:{level:'Limited'}}});
  const result = shortlist([...blocked,offer('ok',90,2)],workload);
  assert.deepEqual(ids(result.choices), ['ok']);
  assert.deepEqual(ids(result.withheld), ids(blocked));
  assert.equal(shortlist(blocked,workload).pick,undefined);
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

const part = (metric, value, default_weight, status = 'measured') => ({ metric, value, default_weight, status });
const model = (name, ...parts) => ({ model: name, breakdowns: { coding: { parts } } });

test('custom scores renormalize available weights and require some measured evidence', () => {
  const rows = [model('A', part('a', 100, 50), part('b', 60, 20, 'estimated'),
                     part('c', 40, 10, 'cutoff'), part('d', null, 20, 'stale'))];
  const [baseline] = preview(rows, 'coding', {}, false, 0);
  assert.equal(baseline.preview, 82.5);
  assert.equal(baseline.measured, 63);
  assert.equal(preview(rows, 'coding', { a: 10, b: 30, c: 0 }, false, 0)[0].preview, 70);
  assert.equal(preview(rows, 'coding', {}, true, 0)[0].preview, 100);
  assert.equal(preview(rows, 'coding', { a: 0 }, false, 0).length, 0);
  assert.equal(rows[0].preview, undefined);
});

test('tie bands use the group leader, avoiding a chain of near ties', () => {
  const rows = [90, 89.6, 90.4, 89.6].map((score, i) => model(String(i), part('x', score, 100)));
  assert.deepEqual(Array.from(preview(rows, 'coding', {}, false, 0.4), r => r.preview_rank), [1, 1, 3, 3]);
  assert.deepEqual(Array.from(preview(rows, 'coding', {}, false, 0), r => r.preview_rank), [1, 2, 3, 3]);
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
