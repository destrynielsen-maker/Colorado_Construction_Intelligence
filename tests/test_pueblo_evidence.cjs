const assert = require('node:assert/strict');
const { test } = require('node:test');

global.window = {};
require('../public/assets/dashboard-state.js');
const config = window.PermitDashboardConfig;
const permit = {
  permit_number: '2610939', jurisdiction: 'Pueblo and Boone', issued_date: '2026-12-07',
  raw: { source_section: 'City Buildings' }
};
const evidence = 'https://socobd.com/e-content/building-permit-pdf-generation.php?startyear=2026-12-07&endyear=2026-12-07';

test('shows the official issued-building report for the specific issue day', () => {
  assert.equal(config.evidence(new URL(evidence), permit), evidence);
});

test('rejects another issuer, date, hostname and hidden query', () => {
  assert.equal(config.evidence(new URL(evidence), {...permit, jurisdiction:'Pueblo County'}), '');
  assert.equal(config.evidence(new URL(evidence.replace('2026-12-07', '2026-12-08')), permit), '');
  assert.equal(config.evidence(new URL(evidence.replace('socobd.com','example.invalid')), permit), '');
  assert.equal(config.evidence(new URL(evidence + '&startyear=2026-12-08'), permit), '');
});
