const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const flush = () => new Promise(resolve => setImmediate(resolve));

function harness(options = {}) {
  let init, submit, poll, saved;
  const pending = [], requests = [], inputs = {}, statusPending = [];
  const form = {addEventListener(event, fn) { if (event === 'submit') submit = fn; }};
  const document = {
    readyState: 'loading', cookie: '',
    addEventListener(event, fn) { if (event === 'DOMContentLoaded') init = fn; },
    getElementById(id) { return id === 'sample-data-form' ? form : (inputs[id] || null); },
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
  const response = data => ({ok: true, status: 200, json: async () => data});
  const fetch = async (url, options) => {
    if (url === '/api/ble/status' && deferStatus) {
      return new Promise((resolve, reject) => statusPending.push({resolve: data => resolve(response(data)), reject}));
    }
    if (url.startsWith('/api/ble/events')) {
      requests.push(url);
      return new Promise(resolve => pending.push(data => resolve(response(data))));
    }
    if (url.includes('/sample') && options.method === 'POST') {
      saved = JSON.parse(options.body); return response({status: 'ok'});
    }
    return response({latest_event_id: 0, devices: {}});
  };
  const deferStatus = options.deferStatus;
  const sandbox = {
    window: {showToast() {}}, document, fetch, FormData: class {},
    setInterval(fn, ms) { if (ms === 650) poll = fn; return ms; },
    clearInterval() {}, setTimeout() { return 0; }, console,
  };
  vm.runInNewContext(fs.readFileSync('tebupi_web/static/tebupi_addon.js', 'utf8'), sandbox);
  init();
  return {api: sandbox.window.TebuPiAddon, inputs, pending, requests, statusPending,
    poll: () => poll(), saved: () => saved,
    async save() { submit({preventDefault() {}}); await flush(); await flush(); }};
}

test('slow overlapping BLE polls cannot add the same event twice', async () => {
  const h = harness(); h.api.loadSampleIntoForm(42, {});
  await flush(); await flush();
  const a = h.poll(), b = h.poll(); await flush();
  const data = {latest_event_id: 1, events: [{event_id: 1, device: 'npk',
    payload: {seq: 1, n: 100, p: 50, k: 80, h: 60, t: 25, ec: 700, ph: 6.5}}]};
  h.pending.splice(0).forEach(resolve => resolve(data));
  await Promise.all([a, b]); await h.save();
  assert.equal(h.saved().npk_samples.length, 1);
});

test('manual entry preserves unmeasured fields and optical confidence as null', async () => {
  const h = harness(); h.api.loadSampleIntoForm(42, {});
  for (const [id, value] of Object.entries({'man-npk-n':'10', 'man-npk-p':'20', 'man-npk-k':'30', 'man-brix-val':'18.5'})) h.inputs[id] = {value};
  h.api.addManualNpkFromInputs(); h.api.addManualBrixFromInput(); await h.save();
  assert.equal(h.saved().npk_samples[0].ph, null);
  assert.equal(h.saved().npk_samples[0].t, null);
  assert.equal(h.saved().brix_samples[0].conf, null);
  assert.equal(h.saved().brix_samples[0].source, 'manual');
});

test('an older badge response cannot initialize the new sample baseline', async () => {
  const h = harness({deferStatus: true});
  h.api.loadSampleIntoForm(42, {});
  h.statusPending[0].resolve({latest_event_id: 10, devices: {}});
  h.statusPending[1].reject(new Error('temporary status failure'));
  await flush(); await flush();
  const work = h.poll(); await flush();
  if (h.statusPending[2]) h.statusPending[2].resolve({latest_event_id: 50, devices: {}});
  h.pending.splice(0).forEach(resolve => resolve({latest_event_id: 50, events: []}));
  await work;
  assert.equal(h.requests.length, 0, 'A failed modal baseline must be retried before any events request');
});
