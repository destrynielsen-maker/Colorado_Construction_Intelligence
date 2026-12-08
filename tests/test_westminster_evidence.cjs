const assert = require('node:assert/strict');
const { test } = require('node:test');

global.window = {};
require('../public/assets/dashboard-state.js');

const config = window.PermitDashboardConfig;
const url = 'https://develop.cityofwestminster.us/eTRAKiT/Search/Permit.aspx?ActivityNo=BLDG26-4765';
const permit = { jurisdiction: 'Westminster', permit_number: 'BLDG26-4765',
  raw: { source_issued_validated: true } };

test('shows the official page for the exact Westminster permit', () => {
  assert.equal(config.evidence(new URL(url), permit), url);
});

test('rejects another case, source, and extra URL parameters', () => {
  assert.equal(config.evidence(new URL(url), { ...permit, jurisdiction: 'Arvada' }), '');
  assert.equal(config.evidence(new URL(url), { ...permit, raw: {} }), '');
  assert.equal(config.evidence(new URL(url.replace('4765', '4766')), permit), '');
  assert.equal(config.evidence(new URL(url.replace('develop.cityofwestminster.us', 'example.invalid')), permit), '');
  assert.equal(config.evidence(new URL(url + '&ActivityNo=BLDG26-4766'), permit), '');
});
