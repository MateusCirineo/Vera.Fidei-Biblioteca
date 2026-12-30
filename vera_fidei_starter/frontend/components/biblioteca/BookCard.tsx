import Link from 'next/link'
import type { Book } from '@/lib/types'
import { formatLanguage } from '@/lib/language'
import { publisherForBook, UNKNOWN_PUBLISHER } from '@/lib/publisher'
import { displayTitle } from '@/lib/catalogDisplay'
import BookCover from './BookCover'

export default function BookCard({ book }: { book: Book }) {
  const publisher = publisherForBook(book, book.canonical_author ?? book.author)
  const edition = publisher !== UNKNOWN_PUBLISHER ? publisher : book.edition_label || book.source_label
  const authority = book.is_primary_source ? 'Fonte primária' : book.library_section === 'documentos' ? 'Documento' : 'Apoio'
  const files = book.files?.length ?? 0
  const info = [
    edition, book.document_year, book.language && formatLanguage(book.language),
    book.document_status, files > 1 ? files.toLocaleString('pt-BR') + ' arquivos' : files ? 'PDF' : null,
    book.chunk_count != null ? book.chunk_count.toLocaleString('pt-BR') + ' trechos' : null,
  ].filter(Boolean).join(' · ')

  return (
    <Link
      href={`/biblioteca/${book.id}`}
      prefetch={false}
      className="group flex items-center gap-4 rounded-lg border border-fundo-borda bg-fundo-card p-3.5 transition-colors hover:border-dourado/45 hover:bg-vinho-escuro/10 sm:gap-5 sm:p-4"
    >
      <div className="w-[72px] shrink-0 motion-safe:transition-transform motion-safe:group-hover:-translate-y-0.5 sm:w-[88px]">
        <BookCover book={book} />
      </div>
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <p className="text-[10px] font-semibold tracking-[0.12em] text-dourado-claro uppercase">
          {[book.collection, authority].filter(Boolean).join(' · ')}
        </p>
        <p className="mt-1.5 font-garamond text-xl leading-tight font-semibold text-texto group-hover:text-dourado-claro sm:text-2xl">
          {displayTitle(book)}
        </p>
        {book.author && <p className="mt-1 text-sm leading-snug text-texto">{book.author}</p>}
        {info && <p className="mt-2 text-xs leading-relaxed text-texto-secundario">{info}</p>}
      </div>
      <span aria-hidden="true" className="hidden text-xl text-dourado sm:block">›</span>
    </Link>
  )
}
