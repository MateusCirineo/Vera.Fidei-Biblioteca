import type { Book } from './types'

export function displayTitle(book: Book) {
  const suffix = book.author ? ' — ' + book.author : ''
  return suffix && book.title.endsWith(suffix) ? book.title.slice(0, -suffix.length) : book.title
}

export function coverDesign(book: Book) {
  const title = displayTitle(book)
  const series = book.collection
  const volume = book.volume_number
  const stamp = volume ? 'VOL. ' + volume : book.document_year?.toString() || 'VERA · FIDEI'
  if (series === 'PL') return { color: 'wine', title: 'Patrologia Latina', stamp }
  if (series === 'PG') return { color: 'blue', title: 'Patrologia Graeca', stamp }
  if (series === 'PO') return { color: 'amber', title: 'Patrologia Orientalis', stamp }
  if (/^Suma Teológica\b/i.test(title)) return { color: 'green', title: 'Suma Teológica', stamp }
  if (series === 'PT') return { color: 'plum', title: 'Patrística', stamp }
  if (series === 'MAG') return { color: 'amber', title: 'Magistério', stamp }
  if (series === 'CIC') return { color: 'blue', title: 'Catecismo', stamp }
  if (book.document_type === 'concilio') return { color: 'plum', title: 'Concílios', stamp }
  const label = title.split(' — ')[0]
  return {
    color: book.library_section === 'patristica' ? 'rust' : series === 'TEO' ? 'green' : 'wine',
    title: label.length <= 20 && label.split(' ').every(word => word.length <= 10)
      ? label : (book.library_section === 'patristica' ? 'Patrística' : 'Vera Fidei'),
    stamp,
  }
}
