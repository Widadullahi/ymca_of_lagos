import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = ts.transpileModule(readFileSync(new URL('../src/api/paymentCheckout.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
function setup() {
  const redirects = [], errors = [], stored = new Map(), session = new Map();
  const storage = (map) => ({
    setItem: (key, value) => map.set(key, value),
    getItem: key => map.get(key) ?? null,
    removeItem: key => map.delete(key),
  });
  const context = { exports: {}, URL, URLSearchParams, window: { location: { assign: url => redirects.push(url) } }, localStorage: storage(stored), sessionStorage: storage(session) };
  vm.runInNewContext(source, context);
  return { open: data => context.exports.startPaymentCheckout(data, error => errors.push(error)),
    getLink: reference => context.exports.getFirstChekoutLink(reference),
    clear: reference => context.exports.clearPaymentReference(reference),
    redirects, errors, stored, session };
}
test('FirstChekOut preserves the YMCA reference and checkout tab link', async () => {
  const app = setup();
  const payment_url = 'https://paymentcheckoutui.azurewebsites.net/?code=test';
  await app.open({ payment_gateway: 'firstchekout', payment_url, payment_reference: 'reference' });
  assert.deepEqual(app.redirects, ['/payment?reference=reference&checkout=firstchekout']);
  assert.equal(app.stored.get('payment_reference'), 'reference');
  assert.equal(app.getLink('reference'), payment_url);
  assert.equal(app.getLink('different-reference'), null);
  app.clear('reference');
  assert.equal(app.getLink('reference'), null);
  assert.equal(app.stored.has('payment_reference'), false);
});
test('legacy Paystack checkout remains compatible', async () => {
  const app = setup();
  await app.open({ payment_url: 'https://checkout.paystack.com/test', payment_reference: 'reference' });
  assert.deepEqual(app.redirects, ['https://checkout.paystack.com/test']);
  assert.equal(app.stored.get('payment_reference'), 'reference');
});
test('rejects missing data, insecure URLs, untrusted hosts, and mismatched provider', async () => {
  for (const payment_url of [undefined, 'http://paymentcheckoutui.azurewebsites.net/test',
    'https://example.com/test', 'https://paymentcheckoutui.azurewebsites.net.example.com/test',
    'https://evil@paymentcheckoutui.azurewebsites.net/test', 'https://checkout.paystack.com/test',
    'javascript:alert(1)']) {
    const app = setup();
    await app.open({ payment_gateway: 'firstchekout', payment_url, payment_reference: 'reference' });
    assert.equal(app.redirects.length, 0);
    assert.equal(app.errors.length, 1);
  }
});
