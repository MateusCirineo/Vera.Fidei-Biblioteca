import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { groupAcervoResults, ocrPageInfo } from '../lib/acervoResults.ts'

const locator = {
  chunk_id: 1, book_id: 2052, book_file_id: 4016, pdf_page: 399,
  work_title: 'Comentários a São João III', author: 'Santo Agostinho',
  source_fidelity: 'unverified_ocr', text: '', translation_text: null,
}
const verified = {
  ...locator, chunk_id: 2, text: 'não lhe tirou as esperanças',
  source_fidelity: 'verified_transcription',
}
const note = {
  ...locator, chunk_id: 3, match_type: 'related', content_role: 'notes', source_fidelity: 'source_text',
  book_id: 2026, book_file_id: 3990, pdf_page: 68, work_title: 'Explicação das Cartas',
}

test('uma página relacionada identifica a obra sem atribuir ou exibir a redação de uma nota', () => {
  const cached = { ...note, text: 'nota bruta', translation_text: 'nota bruta', chunk_author: 'nota bruta',
    matched_query: 'nota bruta', source_warning: 'nota bruta', chapter_or_section: 'nota bruta' }
  for (const row of [note, cached]) {
    const { readable, related, locators, workCount, summary } = groupAcervoResults([row])
    assert.deepEqual(readable, [])
    assert.deepEqual(locators, [])
    assert.deepEqual(related, [row])
    assert.equal(summary, '1 página relacionada')
    assert.equal(workCount, 1)
    assert.deepEqual(ocrPageInfo(row, 'Ama e faze'), {
      title: 'Explicação das Cartas', author: null, page: 68,
      pdfHref: '/viewer/pdf?file=%2Fapi%2Fpdfs%2F3990&page=68&locate=Ama+e+faze',
      bookHref: '/biblioteca/2026',
    })
  }
})

test('o leitor recebe apenas a consulta digitada, limitada e codificada como locate', () => {
  const query = 'não lhe tirou as esperanças &quote=mistura# ' + 'a'.repeat(350)
  for (const hit of [locator, note]) {
    const page = ocrPageInfo({ ...hit, matched_query: 'OCR bruto', text: 'OCR bruto' }, query)
    const params = new URL(page.pdfHref, 'https://example.test').searchParams
    assert.equal(params.get('locate'), query.slice(0, 300))
    assert.deepEqual([...params.keys()], ['file', 'page', 'locate'])
    assert.doesNotMatch(ocrPageInfo(hit, '  ').pdfHref, /locate=/)
  }
})

test('as pistas de leitura exigem obra, arquivo, página e fidelidade conhecidos', () => {
  for (const key of ['book_id', 'book_file_id', 'pdf_page']) {
    for (const value of [null, undefined, 0, -1, 1.2, NaN, Number.MAX_SAFE_INTEGER + 1, '68&quote=falso']) {
      assert.deepEqual(groupAcervoResults([{ ...note, [key]: value }]).related, [])
    }
  }
  assert.deepEqual(groupAcervoResults([{ ...note, source_fidelity: 'unknown' }]).related, [])
  const raw = { ...note, source_fidelity: 'unverified_ocr', text: 'OCR bruto' }
  const grouped = groupAcervoResults([raw])
  assert.deepEqual(grouped.related, [])
  assert.deepEqual(grouped.locators, [raw])
})

test('a ordem dos cursores preserva a prioridade de trecho, página relacionada e OCR por edição', () => {
  const ocr = { ...note, chunk_id: 9, source_fidelity: 'unverified_ocr' }
  const reviewed = { ...note, chunk_id: 10, pdf_page: 69, source_fidelity: 'verified_transcription' }
  const quote = { ...note, chunk_id: 11, match_type: 'literal', text: 'Redação conferida.' }
  const altFile = { ...ocr, chunk_id: 12, book_file_id: 4006 }
  const rows = [ocr, note, { ...note, chunk_id: 15 }, reviewed, altFile]
  for (const sequence of [rows, [...rows].reverse()]) {
    const pages = groupAcervoResults(sequence)
    assert.equal(pages.summary, '2 páginas relacionadas · 1 página localizada por OCR')
    assert.deepEqual(pages.locators, [altFile])
    assert.equal(pages.workCount, 1)
    for (const all of [[...sequence, quote], [quote, ...sequence]]) {
      const result = groupAcervoResults(all)
      assert.deepEqual(result.readable, [quote])
      assert.deepEqual(result.related, [reviewed])
      assert.deepEqual(result.locators, [altFile])
    }
  }
})

test('uma página de OCR sem texto legível ainda tem acesso direto ao PDF', () => {
  const { readable, locators, summary } = groupAcervoResults([locator])
  assert.equal(readable.length, 0)
  assert.equal(summary, '1 página localizada por OCR')
  assert.equal(locators.length, 1)
  assert.deepEqual(ocrPageInfo(locators[0]), {
    title: 'Comentários a São João III', author: 'Santo Agostinho', page: 399,
    pdfHref: '/viewer/pdf?file=%2Fapi%2Fpdfs%2F4016&page=399',
    bookHref: '/biblioteca/2052',
  })
})

test('uma resposta antiga não vaza OCR na citação, tradução, metadados ou URL', () => {
  const cached = { ...locator, text: 'OCR bruto', translation_text: 'OCR bruto',
    matched_query: 'OCR bruto', chapter_or_section: 'OCR bruto', source_warning: 'OCR bruto' }
  const { readable, locators } = groupAcervoResults([cached])
  assert.equal(readable.length, 0)
  assert.deepEqual(ocrPageInfo(locators[0]), ocrPageInfo(locator))
})

test('não inventa página, arquivo ou link de obra quando faltam coordenadas seguras', () => {
  for (const invalid of [null, undefined, 0, -1, 1.2, NaN, '5&quote=texto']) {
    const hit = ocrPageInfo({ ...locator, pdf_page: invalid })
    assert.equal(hit.pdfHref, null)
    assert.equal(hit.bookHref, '/biblioteca/2052')
    assert.equal(ocrPageInfo({ ...locator, book_file_id: invalid }).pdfHref, null)
    assert.equal(ocrPageInfo({ ...locator, book_id: invalid }).bookHref, null)
  }
})

test('a paginação conta páginas recebidas por edição e prefere a transcrição conferida', () => {
  const otherFile = { ...locator, book_file_id: 4111, chunk_id: 3 }
  const pageTwo = { ...locator, pdf_page: 400, chunk_id: 4 }
  const first = [locator, { ...locator, chunk_id: 5 }, otherFile]
  assert.equal(groupAcervoResults(first).summary, '2 páginas localizadas por OCR')
  for (const rows of [[...first, verified, pageTwo], [verified, ...first, pageTwo]]) {
    const { readable, locators, summary } = groupAcervoResults(rows)
    assert.deepEqual(readable, [verified])
    assert.deepEqual(locators, [otherFile, pageTwo])
    assert.equal(summary, '1 trecho disponível · 2 páginas localizadas por OCR')
  }
})

test('um item sem texto ou com fidelidade desconhecida não vira página de OCR', () => {
  const first = groupAcervoResults([{ ...verified, text: '  ' }, { ...verified, source_fidelity: 'unknown' }])
  assert.equal(first.summary, 'Nenhum trecho disponível nesta etapa da busca')
  assert.equal(first.readable.length + first.locators.length, 0)
  const source = { ...verified, chunk_id: 8, pdf_page: 403, source_fidelity: 'source_text' }
  assert.equal(groupAcervoResults([verified, source]).summary, '2 trechos disponíveis')
})

test('trechos diferentes da mesma página continuam disponíveis sem repetir os localizadores', () => {
  const second = { ...verified, chunk_id: 7, source_fidelity: 'source_text', text: 'Mas seguir-me-ás mais tarde.' }
  const alternate = { ...locator, chunk_id: 2, pdf_page: 401 }
  const result = groupAcervoResults([locator, verified, second, alternate, verified, second])
  assert.deepEqual(result.readable, [verified, second])
  assert.deepEqual(result.locators, [])
  assert.equal(result.summary, '2 trechos disponíveis')
  const repeated = { ...locator, pdf_page: 402 }
  assert.equal(groupAcervoResults([locator, repeated]).locators.length, 1)
})

test('conta as obras identificadas entre os itens apresentados sem incluir candidatos descartados', () => {
  const first = { ...locator, chunk_id: 3, book_id: 2053, book_file_id: 4017 }
  const missing = { ...verified, chunk_id: 4, book_id: 2054, text: '' }
  const unknown = { ...verified, chunk_id: 5, book_id: null }
  assert.equal(groupAcervoResults([locator, verified, first, missing, unknown]).workCount, 2)
})

test('a tela oferece localizadores de OCR e mantém cursores mesmo sem texto legível', () => {
  const view = readFileSync(new URL('../components/biblioteca/LibraryView.tsx', import.meta.url), 'utf8')
  assert.doesNotMatch(view, /1–\{contentReadableTotal\}|totalMatchingPages - contentReadableTotal/)
  assert.match(view, /locators\.map\(/)
  assert.match(view, /res\.results\.length === 0 && !res\.next_cursor/)
  assert.match(view, /acervoResults\.length > 0 \|\| contentNextCursor/)
})

test('a biblioteca separa pistas da citação e encaminha a última pesquisa ao leitor', () => {
  const view = readFileSync(new URL('../components/biblioteca/LibraryView.tsx', import.meta.url), 'utf8')
  assert.match(view, /Página relacionada/)
  assert.match(view, /Pista de leitura/)
  assert.match(view, /related\.map\(hit => <PageLink .*?query=\{lastAcervoQuery\}/)
  assert.match(view, /locators\.map\(hit => <PageLink .*?query=\{lastAcervoQuery\}/)
})
