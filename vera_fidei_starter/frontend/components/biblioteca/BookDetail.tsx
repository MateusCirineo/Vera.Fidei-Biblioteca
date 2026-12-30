'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import SaveOfflineButton from '@/components/SaveOfflineButton'
import { getUser, type UserInfo } from '@/lib/auth'
import { indexBookFiles, pageOfBookFiles } from '@/lib/bookFiles'
import { isBookOffline } from '@/lib/offlineBooks'
import {
  buildTrackedViewerHref,
  loadReadingProgressWithFallback,
  restartReadingProgress,
  type ReadingProgressSnapshot,
} from '@/lib/readingProgress'
import type { Book } from '@/lib/types'
import { displayTitle } from '@/lib/catalogDisplay'
import BookCover from './BookCover'
import BookReference from './BookReference'

type FileEntry = ReturnType<typeof indexBookFiles>[number]

function FileRow({ entry, book, user }: { entry: FileEntry; book: Book; user: UserInfo | null }) {
  const { file, title, label } = entry
  const router = useRouter()
  const [progress, setProgress] = useState<ReadingProgressSnapshot | null>(null)
  const [restarting, setRestarting] = useState(false)
  const startPage = file.start_page ?? 1
  const canResume = progress && progress.current_page > startPage
  const resumePage = canResume ? progress.current_page : startPage
  const totalPages = progress?.total_pages ?? null

  // Only the current page mounts rows and loads bookmarks. Filtering keeps
  // matching rows mounted, so typing does not reload the same progress.
  useEffect(() => {
    if (!user) return
    let active = true
    loadReadingProgressWithFallback(user.id, book.id, file.id).then(current => {
      if (active) setProgress(current)
    })
    return () => { active = false }
  }, [user, book.id, file.id])

  async function restartFile() {
    if (!user) return
    setRestarting(true)
    try {
      setProgress(await restartReadingProgress(user.id, file.id, book.id, startPage, totalPages))
      router.push(buildTrackedViewerHref(file.id, book.id, startPage))
    } finally {
      setRestarting(false)
    }
  }

  return (
    <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3">
      <div className="min-w-0 flex-[1_1_13rem]">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {label && (
            <span className="text-xs font-medium whitespace-nowrap text-dourado-claro tabular-nums sm:min-w-22">
              {label}
            </span>
          )}
          <span className="min-w-0 flex-[1_1_10rem] text-sm leading-relaxed text-texto [overflow-wrap:anywhere]">
            {title}
          </span>
        </div>
        {(file.editor || file.translator || file.is_source_alias) && (
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-texto-secundario [overflow-wrap:anywhere]">
            {file.editor && <span>Ed. {file.editor}</span>}
            {file.translator && <span>Trad. {file.translator}</span>}
            {file.is_source_alias && <span>Volume-fonte, p. {startPage}</span>}
          </p>
        )}
      </div>
      {user && (
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={buildTrackedViewerHref(file.id, book.id, resumePage)}
            prefetch={false}
            aria-label={`${canResume ? 'Continuar lendo' : 'Ler'} ${label} ${title}, página ${resumePage}`}
            className="inline-flex min-h-10 items-center rounded-md border border-dourado/40 px-3 text-xs font-medium text-dourado-claro hover:bg-dourado/10"
          >
            {canResume
              ? `Continuar lendo · p. ${resumePage}${totalPages ? ` de ${totalPages}` : ''}`
              : 'Ler PDF'}
          </Link>
          {canResume && (
            <button
              type="button"
              onClick={restartFile}
              disabled={restarting}
              className="min-h-10 px-2 text-xs text-texto-secundario hover:text-dourado disabled:cursor-wait"
              aria-label={`Recomeçar ${label} ${title} na página ${startPage}`}
            >
              {restarting ? 'Recomeçando…' : 'Recomeçar'}
            </button>
          )}
        </div>
      )}
    </li>
  )
}

function BookFiles({ book }: { book: Book }) {
  const search = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [user, setUser] = useState<UserInfo | null>(null)
  const [bookIsOffline, setBookIsOffline] = useState(false)
  const index = useMemo(() => indexBookFiles(book.files ?? []), [book.files])
  const { items, total, pages, current, offset } = pageOfBookFiles(index, query, page)
  const selected = query.trim() && total === 1 ? items[0].file : null
  const redirect = selected
    ? buildTrackedViewerHref(selected.id, book.id, selected.start_page ?? 1)
    : `/biblioteca/${book.id}`

  useEffect(() => {
    let active = true
    getUser().then(current => {
      if (active) setUser(current)
    })
    isBookOffline(book.id).catch(() => false).then(offline => {
      if (active) setBookIsOffline(offline)
    })
    return () => { active = false }
  }, [book.id])

  function filter(value: string) {
    setQuery(value)
    setPage(1)
  }

  return (
    <section aria-labelledby="files-heading">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 id="files-heading" className="font-garamond text-2xl font-medium text-texto">
          {index.length === 1 ? 'Arquivo' : 'Arquivos'}
          {' '}<span className="ml-1 text-base text-dourado-claro">{index.length.toLocaleString('pt-BR')}</span>
        </h2>
        {user ? (
          <div className="flex flex-wrap items-center gap-2">
            <SaveOfflineButton bookId={book.id} title={book.title} />
            {bookIsOffline && (
              <Link href={`/offline/${book.id}`} className="py-2 text-xs text-dourado-claro hover:underline">
                Ler offline
              </Link>
            )}
          </div>
        ) : (
          <Link
            href={`/login?redirect=${encodeURIComponent(redirect)}`}
            prefetch={false}
            className="inline-flex min-h-10 items-center rounded-md bg-dourado px-4 text-sm font-semibold text-fundo hover:bg-dourado-claro"
          >
            Entrar para ler
          </Link>
        )}
      </div>
      {index.length > 1 && (
        <label className="relative block">
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" className="pointer-events-none absolute top-1/2 left-3.5 size-5 -translate-y-1/2 text-dourado">
            <circle cx="10" cy="10" r="7" />
            <path d="m15 15 6 6" />
          </svg>
          <input
            ref={search}
            type="search"
            aria-label="Buscar por número, título ou volume"
            placeholder="Buscar por número, título ou volume"
            value={query}
            onChange={event => filter(event.target.value)}
            className="min-h-12 w-full rounded-lg border border-dourado/30 bg-fundo-card pr-3 pl-11 text-base text-texto placeholder:text-sm placeholder:text-texto-secundario focus:border-dourado"
          />
        </label>
      )}
      {index.length > 1 && (
        <div className="mt-2 flex min-h-10 items-center justify-between gap-2 text-xs text-texto-secundario">
          <span role="status" className="tabular-nums">
            {pages > 1
              ? `${offset + 1}–${offset + items.length} de ${total}`
              : total === 1 ? '1 resultado' : `${total} resultados`}
          </span>
          {pages > 1 && (
            <nav aria-label="Paginação dos arquivos" className="flex gap-1">
              <button
                type="button"
                disabled={current === 1}
                onClick={() => setPage(current - 1)}
                className="min-h-10 px-2 text-dourado-claro hover:underline disabled:text-texto-terciario disabled:no-underline"
              >
                ‹ Anterior
              </button>
              <button
                type="button"
                disabled={current === pages}
                onClick={() => setPage(current + 1)}
                className="min-h-10 px-2 text-dourado-claro hover:underline disabled:text-texto-terciario disabled:no-underline"
              >
                Próxima ›
              </button>
            </nav>
          )}
        </div>
      )}
      {items.length > 0 ? (
        <ul className="divide-y divide-fundo-borda border-t border-fundo-borda">
          {items.map(entry => <FileRow key={entry.file.id} entry={entry} user={user} book={book} />)}
        </ul>
      ) : (
        <div className="border-t border-fundo-borda py-5 text-center text-sm text-texto-secundario">
          <p>Nenhum arquivo encontrado nesta obra.</p>
          <button
            type="button"
            onClick={() => {
              filter('')
              search.current?.focus()
            }}
            className="min-h-10 text-dourado-claro hover:underline"
          >
            Limpar busca
          </button>
        </div>
      )}
    </section>
  )
}

export default function BookDetail({ book }: { book: Book }) {
  return (
    <div className="space-y-5">
      <header className="flex items-center gap-4 border-b border-fundo-borda pb-5 sm:gap-5">
        <div className="aspect-2/3 w-[68px] shrink-0 sm:w-[88px]">
          <BookCover book={book} />
        </div>
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <p className="text-[11px] font-semibold tracking-[0.14em] text-dourado uppercase">
            {book.is_primary_source ? 'Fonte primária' : 'Material de apoio'}
          </p>
          <h1 className="mt-1 font-garamond text-3xl font-semibold leading-tight text-texto sm:text-4xl">
            {displayTitle(book)}
          </h1>
          {book.author && <p className="mt-1 text-base text-texto-secundario">{book.author}</p>}
        </div>
      </header>
      {book.files?.length ? (
        <BookFiles key={book.id} book={book} />
      ) : (
        <p className="text-sm text-texto-secundario">
          {book.source_label === 'Vatican.va'
            ? 'Documento disponível em Vatican.va, com conteúdo indexado para busca e verificação.'
            : 'Nenhum arquivo PDF vinculado ainda.'}
        </p>
      )}
      <BookReference book={book} />
    </div>
  )
}
