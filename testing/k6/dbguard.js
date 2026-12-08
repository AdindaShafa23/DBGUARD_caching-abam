// DBGuard k6 performance test.
// Profiles: baseline | load | spike. All load is bounded by VUS and DURATION (seconds).
//
//   k6 run -e BASE_URL=http://localhost:8000 -e PROFILE=load -e VUS=50 -e DURATION=60 testing/k6/dbguard.js
//
// The script drives the DBGuard "workload" API, whose endpoints each run one realistic database
// operation against the experimental dataset (order history, payment-reference lookup,
// catalog listing, checkout).
import http from 'k6/http';
import { check, sleep } from 'k6';
import crypto from 'k6/crypto';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const PROFILE = (__ENV.PROFILE || 'baseline').toLowerCase();
const VUS = Math.max(1, Math.min(parseInt(__ENV.VUS || '10', 10), 500));
const DURATION = Math.max(10, Math.min(parseInt(__ENV.DURATION || '60', 10), 3600));
const THINK_MS = parseInt(__ENV.THINK_MS || '200', 10);
const MAX_USER = parseInt(__ENV.MAX_USER || '20000', 10);
const MAX_TX = parseInt(__ENV.MAX_TX || '400000', 10);

function s(fraction) {
  return `${Math.max(1, Math.round(DURATION * fraction))}s`;
}

function scenarioFor(profile) {
  if (profile === 'load') {
    return {
      executor: 'ramping-vus', startVUs: 0, gracefulRampDown: '5s',
      stages: [
        { duration: s(0.2), target: Math.max(1, Math.round(VUS * 0.25)) },
        { duration: s(0.2), target: Math.max(1, Math.round(VUS * 0.5)) },
        { duration: s(0.2), target: VUS },
        { duration: s(0.3), target: VUS },
        { duration: s(0.1), target: 0 },
      ],
    };
  }
  if (profile === 'spike') {
    const low = Math.max(1, Math.round(VUS * 0.1));
    return {
      executor: 'ramping-vus', startVUs: low, gracefulRampDown: '5s',
      stages: [
        { duration: s(0.2), target: low },      // normal traffic
        { duration: '5s', target: VUS },        // sudden spike (FRS registration opens)
        { duration: s(0.25), target: VUS },     // sustained peak
        { duration: '5s', target: low },        // drop
        { duration: s(0.3), target: low },      // recovery observation
      ],
    };
  }
  return { executor: 'constant-vus', vus: VUS, duration: `${DURATION}s` };
}

export const options = {
  scenarios: { [PROFILE]: scenarioFor(PROFILE) },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
  thresholds: {
    http_req_failed: [{ threshold: 'rate<0.05', abortOnFail: false }],
    http_req_duration: [{ threshold: 'p(95)<2000', abortOnFail: false }],
  },
  noConnectionReuse: false,
  userAgent: 'dbguard-k6',
};

export default function () {
  const r = Math.random();
  let res;
  if (r < 0.5) {
    const uid = 1 + Math.floor(Math.random() * MAX_USER);
    res = http.get(`${BASE_URL}/api/workload/users/${uid}/orders`, { tags: { endpoint: 'orders' } });
  } else if (r < 0.8) {
    const tx = 1 + Math.floor(Math.random() * MAX_TX);
    // reference codes are 'TRX-' + first 12 hex chars of md5(id), same as the seed script
    const ref = 'TRX-' + crypto.md5(String(tx), 'hex').substring(0, 12).toUpperCase();
    res = http.get(`${BASE_URL}/api/workload/transactions/lookup?reference=${ref}`,
      { tags: { endpoint: 'lookup' } });
  } else if (r < 0.95) {
    const cats = ['Books', 'Electronics', 'Software', 'Courseware', 'Stationery'];
    res = http.get(`${BASE_URL}/api/workload/catalog?category=${cats[Math.floor(Math.random() * cats.length)]}`,
      { tags: { endpoint: 'catalog' } });
  } else {
    res = http.post(`${BASE_URL}/api/workload/checkout`,
      JSON.stringify({ user_id: 1 + Math.floor(Math.random() * MAX_USER), items: 1 + Math.floor(Math.random() * 3) }),
      { headers: { 'Content-Type': 'application/json' }, tags: { endpoint: 'checkout' } });
  }
  check(res, { 'status is 2xx': (x) => x.status >= 200 && x.status < 300 });
  if (THINK_MS > 0) sleep((THINK_MS / 1000) * (0.5 + Math.random()));
}

export function handleSummary(data) {
  const out = {};
  if (__ENV.SUMMARY_PATH) out[__ENV.SUMMARY_PATH] = JSON.stringify(data, null, 2);
  out.stdout = `\nDBGuard k6 ${PROFILE}: ${data.metrics.http_reqs ? data.metrics.http_reqs.values.count : 0} requests, `
    + `p95=${data.metrics.http_req_duration ? data.metrics.http_req_duration.values['p(95)'].toFixed(1) : '-'} ms\n`;
  return out;
}
