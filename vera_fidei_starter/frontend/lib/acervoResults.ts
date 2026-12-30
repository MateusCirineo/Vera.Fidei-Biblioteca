import type { AcervoSearchResult } from './types'

function validId(value: number | null): value is number {
  return value !== null && Number.isSafeInteger(value) && value > 0
}

// Page links use only catalog coordinates and the reader's own query.
// Never infer a quote or an attribution from a note or from cached OCR.
export function ocrPageInfo(hit: AcervoSearchResult, query = '') {
  const page = validId(hit.pdf_page) ? hit.pdf_page : null
  const params = page && validId(hit.book_file_id)
    ? new URLSearchParams({ file: `/api/pdfs/${hit.book_file_id}`, page: String(page) })
    : null
  const locate = query.trim().slice(0, 300)
  if (locate) params?.set('locate', locate)
  return {
    title: hit.work_title || 'Obra do acervo',
    author: hit.source_fidelity === 'unverified_ocr' ? hit.author : null,
    page,
    pdfHref: params ? `/viewer/pdf?${params}` : null,
    bookHref: validId(hit.book_id) ? `/biblioteca/${hit.book_id}` : null,
  }
}

function sourceKey(hit: AcervoSearchResult) {
  const owner = validId(hit.book_file_id) ? `file:${hit.book_file_id}`
    : validId(hit.book_id) ? `book:${hit.book_id}` : null
  return owner && validId(hit.pdf_page) ? `${owner}:page:${hit.pdf_page}` : `chunk:${hit.chunk_id}`
}

export function groupAcervoResults(results: AcervoSearchResult[]) {
  // Keep distinct passages on the same page. A verified passage supersedes
  // a page locator regardless of which cursor delivered it first.
  const ids = new Set<number>()
  const pages = new Set<string>()
  const trusted = (hit: AcervoSearchResult) =>
    hit.source_fidelity === 'source_text' || hit.source_fidelity === 'verified_transcription'
  const readable = results.filter(hit => {
    if (hit.match_type === 'related' || !trusted(hit) || !hit.text?.trim() || ids.has(hit.chunk_id)) return false
    ids.add(hit.chunk_id)
    pages.add(sourceKey(hit))
    return true
  })
  function claimPage(hit: AcervoSearchResult) {
    const key = sourceKey(hit)
    if (ids.has(hit.chunk_id) || pages.has(key)) return false
    ids.add(hit.chunk_id)
    pages.add(key)
    return true
  }
  const related = results.filter(hit =>
    hit.match_type === 'related' && trusted(hit) && validId(hit.book_id) &&
    validId(hit.book_file_id) && validId(hit.pdf_page) && claimPage(hit))
  const locators = results.filter(hit => hit.source_fidelity === 'unverified_ocr' && claimPage(hit))
  const counts = []
  if (readable.length) counts.push(readable.length === 1 ? '1 trecho disponível' : `${readable.length} trechos disponíveis`)
  if (related.length) counts.push(related.length === 1 ? '1 página relacionada' : `${related.length} páginas relacionadas`)
  if (locators.length) counts.push(locators.length === 1 ? '1 página localizada por OCR' : `${locators.length} páginas localizadas por OCR`)
  const workCount = new Set([...readable, ...related, ...locators].map(hit => hit.book_id).filter(validId)).size
  return { readable, related, locators, workCount, summary: counts.join(' · ') || 'Nenhum trecho disponível nesta etapa da busca' }
}
