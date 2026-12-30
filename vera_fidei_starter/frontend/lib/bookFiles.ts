import type { BookFile } from './types'

const PAGE_SIZE = 10
const byTitle = new Intl.Collator('pt-BR', { numeric: true, sensitivity: 'base' })

function normalize(value: string) {
  return value.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
    .replace(/\b(?:n\.?[º°]|numero)\s*(?=\d)/g, '')
    .replace(/\bvolume\b/g, 'vol')
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
}

export function indexBookFiles(files: BookFile[]) {
  return files.map(file => {
    const name = file.original_filename.replace(/\.pdf\s*$/i, '').replace(/_/g, ' ').trim()
    // Keep alternate numbering such as “Sermão 473 (30)” with the identifier.
    const sermon = name.match(/^(Sermão\s+\d+(?:\s+\(\d+\))?)\s+\((.+)\)$/i)
    const volume = file.volume_number == null ? '' : 'Vol. ' + file.volume_number
    const text = normalize([name, volume, file.editor, file.translator].join(' '))
    return {
      file,
      label: sermon?.[1] ?? (/^Sermão\s+\d+$/i.test(name) ? '' : volume),
      title: sermon?.[2] ?? name,
      text,
      numbers: text.match(/\d+/g)?.map(Number) ?? [],
    }
  }).sort((a, b) =>
    (a.file.volume_number ?? Infinity) - (b.file.volume_number ?? Infinity)
    || byTitle.compare(a.title, b.title)
  )
}

export function pageOfBookFiles(index: ReturnType<typeof indexBookFiles>, query: string, page: number) {
  const terms = normalize(query).split(' ').filter(Boolean)
  const matches = terms.length ? index.filter(row => terms.every(term =>
    /^\d+$/.test(term) ? row.numbers.includes(Number(term)) : row.text.includes(term)
  )) : index
  const total = matches.length
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const current = Math.min(Math.max(page, 1), pages)
  const offset = (current - 1) * PAGE_SIZE
  return { items: matches.slice(offset, offset + PAGE_SIZE), total, pages, current, offset }
}
