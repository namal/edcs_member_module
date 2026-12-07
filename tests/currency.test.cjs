const assert = require('node:assert/strict');
const { test } = require('node:test');
const currency = require('../static/js/currency.js');
const { calculate } = require('../static/js/contribution-balances.js');

test('currency grouping and rounding preserve decimal precision', () => {
  assert.equal(currency.format('1234567.89'), '1,234,567.89');
  assert.equal(currency.format('9999999999999999.99'), '9,999,999,999,999,999.99');
  assert.equal(currency.format('-1234.565'), '-1,234.57');
  assert.equal(currency.format('0'), '0.00');
  assert.equal(currency.format(null), '—');
});

test('grouped inputs normalize for calculations and malformed grouping stays invalid', () => {
  assert.equal(currency.raw('1,234,567.89'), '1234567.89');
  assert.equal(currency.minor('1,234.56'), 123456n);
  assert.equal(currency.minor('1,23.45'), null);
  assert.equal(currency.minor('1,234.567'), null);
  assert.equal(currency.raw('1,23.45'), '1,23.45');
  const result = calculate('3,000.00', ['1,700.00'], ['600.00', '200.00', '500.00']);
  assert.equal(result.valid, true);
  assert.equal(result.remaining, 0);
  assert.equal(calculate('3,00.00', ['1700'], []).valid, false);
});
