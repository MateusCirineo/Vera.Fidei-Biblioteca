import type { PDFDocumentProxy } from 'pdfjs-dist'

/** A library hint is independent of citations and saved reading progress. */
export function pageLocatorQuery(params: Pick<URLSearchParams, 'get'>): string {
  if (params.get('reading') === '1' || params.get('quote') || params.get('fallbackQuote')) return ''
  const page = Number(params.get('page'))
  const term = params.get('locate')?.trim() ?? ''
  return Number.isSafeInteger(page) && page > 0 && term.length >= 2 && term.length <= 300 ? term : ''
}

function fold(value: string) {
  return value.normalize('NFD').replace(/[\u0300-\u036f\u00ad]/g, '')
    .toLowerCase().replace(/\s+/g, ' ').trim()
}

/** Only navigate on one complete phrase in the existing PDF text layer.
 * Neither the hit nor the page is proof of authorship. */
export async function locateNearbyPage(
  pdf: PDFDocumentProxy, hint: number, query: string, signal?: AbortSignal,
): Promise<number | null> {
  const term = fold(query)
  if (!Number.isSafeInteger(hint) || hint < 1 || hint > pdf.numPages || !/[\p{L}\p{N}]/u.test(term)) return null
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const exact = new RegExp('(?<![\\p{L}\\p{N}])' + escaped + '(?![\\p{L}\\p{N}])', 'gu')
  let found: number | null = null
  try {
    for (const n of [hint, hint + 1, hint - 1]) {
      if (n < 1 || n > pdf.numPages) continue
      if (signal?.aborted) return null
      const page = await pdf.getPage(n)
      if (signal?.aborted) return null
      const { items } = await page.getTextContent()
      if (signal?.aborted) return null
      const text = fold(items.map(item => 'str' in item ? item.str : '').join(' '))
      const match = exact.exec(text)
      if (!match) continue
      if (found || exact.exec(text)) return null
      if (/\b(?:nao|nem|nunca|jamais|non|not)(?: se)? $/u.test(text.slice(0, match.index))) return null
      found = n
    }
    return found
  } catch {
    // An unreadable page prevents us from disambiguating the nearby matches.
    return null
  }
}
