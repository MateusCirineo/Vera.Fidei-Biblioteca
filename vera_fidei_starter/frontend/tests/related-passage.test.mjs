import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'

const require = createRequire(import.meta.url)
const ts = require('typescript')
const { createElement } = require('react')
const { renderToStaticMarkup } = require('react-dom/server')

// Render the result without starting Next or loading any API clients.
function component(name, imports = {}) {
  const file = new URL(`../components/verificador/${name}.tsx`, import.meta.url)
  const { outputText } = ts.transpileModule(readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  })
  const exports = {}
  new Function('require', 'exports', outputText)(id => imports[id] ?? require(id), exports)
  return exports.default
}

const Result = component('VerificationResult', {
  './StatusBadge': component('StatusBadge'),
  './MatchReferenceCard': () => { throw Error('Unexpected reference') },
  '@/lib/api': { getPdfUrl: id => `/api/pdfs/${id}` },
  '@/lib/auth': {}, '@/lib/http': {}, '@/lib/language': {},
})
const note = {
  kind: 'partial', excerpt: 'Ama e faze o que quiseres', work: 'Explicação das Cartas',
  pdf_file_id: 3990, pdf_page: 68,
}
function render(passage, userPlan, status = 'NAO_ENCONTRADA') {
  return renderToStaticMarkup(createElement(Result, {
    result: { status_code: status, confidence: 'Baixa', history_id: 1, related_passage: passage },
    originalQuery: 'Ama e faze o que quiseres com o dinheiro dos outros', userPlan,
  }))
}

test('a passagem parcial não vira evidência nem exportação da consulta rejeitada', () => {
  const html = render(note, 'catequista')
  for (const text of ['Não encontrada', 'Trecho relacionado', note.excerpt, note.work, 'p. 68',
    'Conferir no PDF', 'não confirma', 'autoria']) assert.ok(html.includes(text), text)
  assert.match(html, /Evidências<\/p><p[^>]*>0<\/p>/)
  assert.doesNotMatch(html, /Fonte primária|Exportar referência|dinheiro/)
  const href = html.match(/href="(\/viewer\/pdf\?[^"]+)"/)[1]
  const params = new URL(href.replaceAll('&amp;', '&'), 'https://example.test').searchParams
  assert.equal(params.get('file'), '/api/pdfs/3990')
  assert.equal(params.get('page'), '68')
  assert.equal(params.get('quote'), note.excerpt)
})

test('a dica de contexto preserva a negação e exige coordenadas válidas para o link', () => {
  const context = { ...note, kind: 'context', excerpt: 'não destrói a sua esperança' }
  for (const key of ['pdf_file_id', 'pdf_page']) {
    for (const value of [null, undefined, 0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, '68&quote=falso']) {
      const html = render({ ...context, [key]: value }, 'magisterio')
      assert.ok(html.includes(context.excerpt))
      assert.doesNotMatch(html, /Conferir no PDF|viewer\/pdf|quote=falso/)
    }
  }
})

test('sem diagnóstico, plano elegível ou veredito compatível, omite o cartão', () => {
  for (const html of [render(undefined, 'catequista'), render(null, 'catequista'),
    render({ ...note, excerpt: '   ' }, 'catequista'), render(note, 'fiel'), render(note, undefined),
    render(note, 'catequista', 'CONFIRMADA_EXATA')]) {
    assert.doesNotMatch(html, /Trecho relacionado|Conferir no PDF|Explicação das Cartas/)
  }
})
