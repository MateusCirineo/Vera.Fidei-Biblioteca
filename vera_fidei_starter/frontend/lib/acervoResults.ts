import type { AcervoSearchResult } from './types'

function validId(value: number | null): value is number {
  return value !== null && Number.isSafeInteger(value) && value > 0
}

// A locator is a pointer to a scan. Even cached responses containing OCR or
// translations must supply only catalog metadata and the physical coordinates.
export function ocrPageInfo(hit: AcervoSearchResult) {
  const page = validId(hit.pdf_page) ? hit.pdf_page : null
  const params = page && validId(hit.book_file_id)
    ? new URLSearchParams({ file: `/api/pdfs/${hit.book_file_id}`, page: String(page) })
    : null
  return {
    title: hit.work_title || 'Obra do acervo',
    author: hit.author,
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
  const readable = results.filter(hit => {
    const verified = hit.source_fidelity === 'source_text' || hit.source_fidelity === 'verified_transcription'
    if (!verified || !hit.text?.trim() || ids.has(hit.chunk_id)) return false
    ids.add(hit.chunk_id)
    pages.add(sourceKey(hit))
    return true
  })
  const locators = results.filter(hit => {
    if (hit.source_fidelity !== 'unverified_ocr' || ids.has(hit.chunk_id)) return false
    const key = sourceKey(hit)
    if (pages.has(key)) return false
    ids.add(hit.chunk_id)
    pages.add(key)
    return true
  })
  const counts = []
  if (readable.length) counts.push(readable.length === 1 ? '1 trecho disponível' : `${readable.length} trechos disponíveis`)
  if (locators.length) counts.push(locators.length === 1 ? '1 página localizada por OCR' : `${locators.length} páginas localizadas por OCR`)
  const workCount = new Set([...readable, ...locators].map(hit => hit.book_id).filter(validId)).size
  return { readable, locators, workCount, summary: counts.join(' · ') || 'Nenhum trecho disponível nesta etapa da busca' }
}
