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
  './MatchReferenceCard': () => createElement('div', null, 'Referência da obra'),
  '@/lib/api': { getPdfUrl: id => `/api/pdfs/${id}` },
  '@/lib/auth': {}, '@/lib/http': {}, '@/lib/language': { formatLanguage: () => 'português' },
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
  assert.doesNotMatch(html, /Referência da obra|Fonte primária|Exportar referência|dinheiro/)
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

function renderEvidence(reference, fields = {}, userPlan = 'apologeta') {
  return renderToStaticMarkup(createElement(Result, {
    result: { status_code: 'CONFIRMADA_EXATA', confidence: 'Alta', reference, matched_excerpt: 'A paz', ...fields },
    userPlan,
  }))
}

test('uma referência com trecho e tradução continua sendo uma única evidência', () => {
  for (const fields of [{}, { matched_translation: 'A paz' }]) {
    assert.match(renderEvidence({}, fields), /Evidências<\/p><p[^>]*>1<\/p>/)
  }
  for (const fields of [{ matched_excerpt: ' ' }, { reference: null }, { status_code: 'NAO_ENCONTRADA' }]) {
    assert.match(renderEvidence({}, fields), /Evidências<\/p><p[^>]*>0<\/p>/)
  }
})

test('indica como a redação foi obtida e orienta a citação pela edição consultada', () => {
  const source = renderEvidence({ text_basis: 'source_text', wording_match: 'normalized' }, {}, 'catequista')
  assert.match(source, /Texto nativo da edição/)
  assert.match(source, /normalização.*grafia da edição/)
  const reviewed = renderEvidence({ text_basis: 'visual_transcription', wording_match: 'literal' })
  assert.match(reviewed, /Transcrição conferida visualmente/)
  assert.match(reviewed, /Correspondência literal/)
  const pdf = renderEvidence({ text_basis: 'pdf_text', wording_match: 'variant' })
  assert.match(pdf, /camada de texto do PDF/)
  assert.match(pdf, /A redação difere da consulta/)
  assert.doesNotMatch(pdf, /conferida visualmente/)
})

test('avisa sobre texto não verificado e distingue a comparação com uma tradução', () => {
  const unchecked = renderEvidence({ text_basis: 'unverified_index' })
  assert.match(unchecked, /Texto do índice sem revisão.*[Cc]onfira.*antes de citar/)
  assert.doesNotMatch(unchecked, /Trecho da fonte|conferida visualmente/)
  assert.match(unchecked, /Evidências<\/p><p[^>]*>0<\/p>/)
  const pending = renderEvidence({ text_basis: 'unverified_index' }, {
    status_code: 'REVISAO_NECESSARIA', matched_excerpt: null, history_id: 1,
  })
  assert.match(pending, /Revisão necessária/)
  assert.doesNotMatch(pending, /Exportar referência acadêmica|BibTeX/)
  assert.match(renderEvidence({ text_basis: 'pdf_text' }, { history_id: 1 }), /BibTeX/)
  assert.match(pending, /Referência da obra/)
  assert.match(pending, /antes de citar/)
  assert.match(pending, /Evidências<\/p><p[^>]*>0<\/p>/)
  const translated = renderEvidence({ wording_match: 'translation' }, {
    status_code: 'TRADUCAO_FIEL', matched_translation: 'A paz', translation_fidelity: 'fiel',
  })
  assert.match(translated, /comparação usou a tradução de referência/)
  assert.match(translated, /não comprova.*fidelidade ao original/)
  assert.match(translated, /Coincide com a tradução consultada/)
  assert.doesNotMatch(translated, /Tradução fiel/)
  assert.match(renderEvidence({}, { matched_translation: 'A paz' }), /não comprova.*fidelidade ao original/)
})

test('não presume revisão ou equivalência sem dados nem exibe a base em planos sem referência', () => {
  for (const html of [
    renderEvidence({}), renderEvidence({ text_basis: null, wording_match: null }),
    renderEvidence({ text_basis: 'visual_transcription', wording_match: 'literal' }, {}, 'fiel'),
  ]) {
    assert.doesNotMatch(html, /Transcrição conferida|Correspondência literal|Texto nativo da edição|camada de texto do PDF/)
  }
  const restricted = renderEvidence({ edition_label: 'Edição privada' }, {}, 'fiel')
  assert.doesNotMatch(restricted, /Edição privada|Referência da obra|A paz/)
  const textOnly = renderEvidence({}, { matched_translation: 'Tradução reservada', context_before: 'Contexto reservado' }, 'catequista')
  assert.match(textOnly, /Trecho da fonte/)
  assert.doesNotMatch(textOnly, /Tradução reservada|Contexto reservado/)
})
