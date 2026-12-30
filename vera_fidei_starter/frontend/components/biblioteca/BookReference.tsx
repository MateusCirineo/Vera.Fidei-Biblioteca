import { useState } from 'react'
import Link from 'next/link'
import FavoriteButton from '@/components/favorites/FavoriteButton'
import { formatLanguage } from '@/lib/language'
import { publisherForBook, UNKNOWN_PUBLISHER } from '@/lib/publisher'
import type { Book } from '@/lib/types'

export default function BookReference({ book }: { book: Book }) {
  const [copied, setCopied] = useState(false)
  const publisher = publisherForBook(book, book.canonical_author ?? book.author)
  const reference = [book.author, book.title, book.edition_label || book.source_label, book.document_year]
    .filter(Boolean).join(' — ')
  const metadata = [
    { label: 'Coleção', value: book.collection },
    { label: 'Idioma', value: book.language ? formatLanguage(book.language) : null },
    { label: 'Editora', value: publisher !== UNKNOWN_PUBLISHER ? publisher : null },
    { label: 'Edição', value: book.edition_label },
    { label: 'Fonte', value: book.source_label !== book.edition_label ? book.source_label : null },
    { label: 'Papa', value: book.pope },
    { label: 'Ano', value: book.document_year },
    { label: 'Status', value: book.document_status },
    { label: 'Trechos indexados', value: book.chunk_count?.toLocaleString('pt-BR') },
  ].filter(item => item.value !== null && item.value !== undefined && item.value !== '')

  async function copyReference() {
    await navigator.clipboard.writeText(reference || book.title)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1800)
  }

  return (
    <section className="space-y-4 border-t border-fundo-borda pt-4">
      <div className="flex flex-wrap items-center gap-2">
        <FavoriteButton
          payload={{
            kind: 'book',
            item_id: String(book.id),
            title: book.title,
            subtitle: [book.author, book.edition_label || book.source_label].filter(Boolean).join(' - ') || null,
            href: `/biblioteca/${book.id}`,
            source: book.collection || book.source_label || undefined,
            metadata: { author: book.author, collection: book.collection, language: book.language },
          }}
          compact
        />
        <button
          type="button"
          onClick={copyReference}
          className="rounded-md border border-dourado/35 px-3 py-1.5 text-xs font-medium text-dourado transition-colors hover:bg-dourado/10"
        >
          {copied ? 'Copiada' : 'Copiar referência'}
        </button>
        <Link
          href="/verificador"
          className="rounded-md border border-fundo-borda px-3 py-1.5 text-xs font-medium text-texto-secundario transition-colors hover:border-dourado/30 hover:text-texto"
        >
          Verificar citação
        </Link>
      </div>
      <details className="text-sm text-texto-secundario">
        <summary className="cursor-pointer py-2 font-garamond text-xl text-texto hover:text-dourado-claro">
          Referência e dados editoriais
        </summary>
        <p className="mt-2 leading-relaxed">{reference}</p>
        <dl className="mt-4 grid gap-4 sm:grid-cols-2">
          {metadata.map(item => (
            <div key={item.label} className="min-w-0 border-l border-dourado/35 pl-3">
              <dt className="text-xs">{item.label}</dt>
              <dd className="mt-0.5 text-texto [overflow-wrap:anywhere]">{item.value}</dd>
            </div>
          ))}
        </dl>
      </details>
    </section>
  )
}
