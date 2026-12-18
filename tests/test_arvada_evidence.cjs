const assert = require('node:assert/strict');
const {test} = require('node:test');
global.window = {};
require('../public/assets/dashboard-state.js');
const config = window.PermitDashboardConfig;
const base = 'https://permits.arvada.org/eTRAKiT3/Search/permit.aspx';
const permit = {state: 'CO', jurisdiction: 'Arvada', permit_number: 'RES25-00938',
  raw: {source_issued_validated: true}};

test('Arvada retained and refreshed rows link only to their verified case', () => {
  const detail = base + '?ActivityNo=RES25-00938';
  assert.equal(config.evidence(new URL(base), permit), '');
  assert.equal(config.evidence(new URL(detail), permit), detail);
  for (const url of [detail + '&ActivityNo=RES25-00939', detail + '#other',
    detail.replace('00938', '00939'), detail.replace('arvada.org', 'example.invalid'),
    detail.replace('https:', 'http:'), detail.replace('permit.aspx', 'other.aspx')]) {
    assert.equal(config.evidence(new URL(url), permit), '');
  }
  for (const change of [{state: 'WY'}, {jurisdiction: 'Westminster'}, {raw: {}},
    {permit_number: 'RES25-00938&Other=1'}]) {
    assert.equal(config.evidence(new URL(detail), {...permit, ...change}), '');
  }
});
