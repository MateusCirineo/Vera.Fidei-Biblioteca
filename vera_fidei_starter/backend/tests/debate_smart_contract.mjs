// Run via test_public_citations.py with DEBATE_SMART_DIR pointing to a trusted local checkout.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const loadClient = file => import(pathToFileURL(resolve(process.argv[2], file)).href);
const responses = JSON.parse(readFileSync(0, 'utf8'));
let current;
let calls = 0;
globalThis.fetch = async (url, options) => {
  assert.equal(new URL(url).pathname, '/api/v1/verificar');
  assert.equal(options.method, 'POST');
  assert.equal(JSON.parse(options.body).citacao, 'Consulta ' + calls);
  calls++;
  return Response.json(current);
};

const { sourceRequest } = await loadClient('api.mjs');
const { veraSource } = await loadClient('public/online-sources.mjs');
const origin = 'https://client.invalid';
for (const [i, data] of responses.entries()) {
  current = data;
  const req = new Request(origin + '/api/verafidei', {
    method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' },
    body: JSON.stringify({ citacao: 'Consulta ' + i }),
  });
  const res = await sourceRequest(req, { VERAFIDEI_API_KEY: 'placeholder' });
  assert.equal(res.status, 200);
  const answer = await res.json();
  assert.equal(answer.status, data.status_code);
  assert.equal(answer.reference.primary, data.reference.is_primary_source);
  assert.equal(answer.reference.collection, '');
  assert.equal(answer.reference.columnStart, null);
  assert.equal(answer.author, data.author ?? '');
  assert.ok(!('quota' in answer) && !('history_id' in answer));
  const source = veraSource(answer, 'pt');
  assert.equal(source.page, String(data.reference.pdf_page));
  assert.equal(source.original, data.reference.is_primary_source);
  if (data.matched_translation) {
    assert.equal(source.excerpt, data.matched_translation);
    assert.equal(source.originalText, data.matched_excerpt);
  } else {
    assert.equal(source.context, [data.context_before, data.matched_excerpt, data.context_after].join(' '));
  }
}
assert.equal(calls, responses.length);
