'use client'

import Link from 'next/link'
import { useState } from 'react'
import type { RelatedPassage, VerifyCitationResponse } from '@/lib/types'
import { formatLanguage } from '@/lib/language'
import StatusBadge from './StatusBadge'
import MatchReferenceCard from './MatchReferenceCard'
import { getAcademicRefUrl, getPdfUrl } from '@/lib/api'
import { authBearerHeaders } from '@/lib/auth'
import { LONG_REQUEST_TIMEOUT_MS, fetchWithTimeout } from '@/lib/http'

const PLAN_ORDER = ['fiel', 'catequista', 'apologeta', 'patristico', 'magisterio']

const TEXT_BASIS = {
  visual_transcription: 'Transcrição conferida visualmente na página do PDF.',
  pdf_text: 'Trecho extraído da camada de texto do PDF.',
  source_text: 'Texto nativo da edição indexada.',
  unverified_index: 'Texto do índice sem revisão comprovada. Confira a página da edição antes de citar.',
}

const WORDING = {
  literal: 'Correspondência literal com o trecho consultado.',
  normalized: 'A correspondência exigiu normalização. Para citar, use a grafia da edição.',
  variant: 'A redação difere da consulta. Compare os trechos antes de citar.',
  translation: 'A comparação usou a tradução de referência.',
}

function hasPlan(userPlan: string | undefined, min: string): boolean {
  if (!userPlan) return false
  return PLAN_ORDER.indexOf(userPlan) >= PLAN_ORDER.indexOf(min)
}

function validCoordinate(value?: number | null): value is number {
  return value != null && Number.isSafeInteger(value) && value > 0
}

function RelatedPassageCard({ passage }: { passage: RelatedPassage }) {
  const { excerpt, work, pdf_file_id: file, pdf_page: page } = passage
  if (!excerpt?.trim() || !work?.trim()) return null
  const params = validCoordinate(file) && validCoordinate(page)
    ? new URLSearchParams({ file: getPdfUrl(file), page: String(page), quote: excerpt.slice(0, 800) })
    : null

  return (
    <section className="space-y-2 rounded-lg border border-fundo-borda bg-fundo-card p-4">
      <h3 className="text-sm font-semibold text-dourado">Trecho relacionado</h3>
      <p className="text-sm text-texto-secundario">
        {passage.kind === 'partial' ? 'Apenas o início tem correspondência.' : 'Confira o sentido no contexto.'}{' '}
        Este trecho não confirma a frase inteira nem sua autoria.
      </p>
      <blockquote className="border-l-2 border-dourado/50 pl-3 text-sm italic leading-relaxed text-texto">
        {excerpt}
      </blockquote>
      <p className="text-sm text-texto-secundario">
        <cite>{work}</cite>{validCoordinate(page) && ` · p. ${page} do PDF`}
      </p>
      {params && (
        <Link
          href={`/viewer/pdf?${params}`}
          prefetch={false}
          className="inline-flex rounded-md border border-dourado/50 px-3 py-2 text-sm font-medium text-dourado hover:bg-dourado/10"
        >
          Conferir no PDF
        </Link>
      )}
    </section>
  )
}

export default function VerificationResult({
  result,
  originalQuery,
  userPlan,
}: {
  result: VerifyCitationResponse
  originalQuery?: string
  userPlan?: string
}) {
  const [exportBusy, setExportBusy] = useState<string | null>(null)

  async function downloadRef(format: 'bibtex' | 'abnt' | 'ris') {
    if (!result.history_id) return
    setExportBusy(format)
    try {
      const url = getAcademicRefUrl(result.history_id, format)
      const res = await fetchWithTimeout(url, { headers: authBearerHeaders() }, {
        timeoutMs: LONG_REQUEST_TIMEOUT_MS,
        timeoutMessage: 'A referência demorou demais para ser gerada. Tente novamente.',
      })
      if (!res.ok) throw new Error('Erro ao gerar referência')
      const text = await res.text()
      const ext = format === 'bibtex' ? 'bib' : format === 'ris' ? 'ris' : 'txt'
      const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
      const objectUrl = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = objectUrl
      a.download = `referencia_vera_fidei.${ext}`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1500)
    } catch {
      // silent — user can retry
    } finally {
      setExportBusy(null)
    }
  }

  const canSeeReference = hasPlan(userPlan, 'catequista')
  const canSeeContext = hasPlan(userPlan, 'apologeta')
  const reference = canSeeReference ? result.reference : null
  const translation = canSeeContext ? result.matched_translation : null
  const sourceLabel = reference?.source_label || reference?.edition_label ||
    (canSeeReference && result.source_version) || 'Acervo indexado do Vera.Fidei'
  const basis = reference?.text_basis
  const wording = reference?.wording_match
  const needsReview = basis === 'unverified_index' || result.status_code === 'REVISAO_NECESSARIA'
  const evidenceCount = result.status_code !== 'NAO_ENCONTRADA' && !needsReview && reference &&
    (result.matched_excerpt?.trim() || translation?.trim()) ? 1 : 0

  return (
    <div className="space-y-5">
      {/* Status */}
      <StatusBadge code={result.status_code} confidence={result.confidence} fallbackLabel={result.label} />

      <section className="rounded-lg border border-dourado/20 bg-dourado/5 px-4 py-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-dourado">
          Base da decisão
        </p>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <div className="border-l border-fundo-borda pl-3">
            <p className="text-xs text-texto-terciario">Confiança</p>
            <p className="mt-0.5 text-sm font-medium text-texto">{result.confidence}</p>
          </div>
          <div className="border-l border-fundo-borda pl-3">
            <p className="text-xs text-texto-terciario">Fonte</p>
            <p className="mt-0.5 truncate text-sm font-medium text-texto">{sourceLabel}</p>
          </div>
          <div className="border-l border-fundo-borda pl-3">
            <p className="text-xs text-texto-terciario">Evidências</p>
            <p className="mt-0.5 text-sm font-medium text-texto">{evidenceCount}</p>
          </div>
        </div>
      </section>

      {result.status_code === 'NAO_ENCONTRADA' && result.related_passage && canSeeReference && (
        <RelatedPassageCard passage={result.related_passage} />
      )}

      {result.status_code !== 'NAO_ENCONTRADA' && (
        <>
          {/* Author / Work */}
          {(result.author || result.work) && (
            <div>
              {result.author && (
                <p className="font-garamond text-lg text-texto">{result.author}</p>
              )}
              {result.work && (
                <p className="text-sm italic text-texto-secundario">{result.work}</p>
              )}
            </div>
          )}

          {/* Reference card */}
          {reference && (
            <MatchReferenceCard
              reference={reference}
              quote={result.status_code === 'TEXTO_DIVERGENTE' ? result.matched_excerpt ?? originalQuery : originalQuery}
              fallbackQuote={result.matched_excerpt ?? undefined}
              canOpenPdf={hasPlan(userPlan, 'fiel')}
            />
          )}
          {reference && (basis || wording || translation) && (
            <div className="space-y-1 border-l-2 border-dourado/50 pl-3 text-sm leading-relaxed text-texto-secundario">
              {basis && <p className={needsReview ? 'font-medium text-amber-300' : undefined}>{TEXT_BASIS[basis]}</p>}
              {wording && !needsReview && <p>{WORDING[wording]}</p>}
              {(wording === 'translation' || translation) && (
                <p>A tradução de referência, por si só, não comprova a fidelidade ao original.</p>
              )}
            </div>
          )}
        </>
      )}

      {/* Aviso de upgrade quando contexto/tradução estão bloqueados */}
      {result.status_code !== 'NAO_ENCONTRADA' && !canSeeReference && (
        <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 flex items-start gap-3">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} className="w-5 h-5 text-dourado flex-shrink-0 mt-0.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 6v6l4 2m6-2a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z" />
          </svg>
          <div>
            <p className="text-sm font-medium text-texto mb-0.5">Referência exata e laudo em PDF</p>
            <p className="text-xs text-texto-terciario leading-relaxed">
              Página, edição, trecho localizado e laudo de verificação ficam disponíveis no plano{' '}
              <Link href="/planos" className="text-dourado hover:underline">Catequista</Link>.
            </p>
          </div>
        </div>
      )}

      {result.status_code !== 'NAO_ENCONTRADA' && result.matched_excerpt && canSeeReference && !canSeeContext && (
        <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 flex items-start gap-3">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} className="w-5 h-5 text-dourado flex-shrink-0 mt-0.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 1 0-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 0 0 2.25-2.25v-6.75a2.25 2.25 0 0 0-2.25-2.25H6.75a2.25 2.25 0 0 0-2.25 2.25v6.75a2.25 2.25 0 0 0 2.25 2.25Z" />
          </svg>
          <div>
            <p className="text-sm font-medium text-texto mb-0.5">Contexto patrístico e relatório de tradução</p>
            <p className="text-xs text-texto-terciario leading-relaxed">
              O trecho anterior e posterior à citação na fonte primária, a tradução de referência e a análise de fidelidade estão disponíveis no plano{' '}
              <Link href="/planos" className="text-dourado hover:underline">Apologeta</Link>.
            </p>
          </div>
        </div>
      )}

      {/* Evidência consultada, inclusive quando a autoria ou o texto divergem. */}
      {result.status_code !== 'NAO_ENCONTRADA' && result.matched_excerpt && canSeeReference && (
        <div className="space-y-3">
          {/* Indicador de fidelidade */}
          {canSeeContext && result.translation_fidelity && result.translation_fidelity !== 'nao_encontrada' &&
            !['TRADUCAO_FIEL', 'TRADUCAO_IMPRECISA'].includes(result.status_code) && (
            <div className={`inline-flex items-center gap-1.5 text-xs font-semibold px-2 py-1 rounded-full ${
              result.translation_fidelity === 'fiel'
                ? 'bg-green-900/40 text-green-400'
                : 'bg-amber-900/40 text-amber-400'
            }`}>
              {result.translation_fidelity === 'fiel' ? 'Coincide com a tradução consultada' : 'Difere da tradução consultada'}
            </div>
          )}

          <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wider text-texto-terciario">
              {needsReview ? 'Trecho do índice' : 'Trecho da fonte'}{result.original_language ? ` (${formatLanguage(result.original_language)})` : ''}
            </p>
            {canSeeContext && result.context_before && (
              <p className="text-xs text-texto-terciario leading-relaxed">
                {result.context_before}
              </p>
            )}
            <blockquote className="border-l-2 border-dourado pl-3 text-sm text-texto leading-relaxed italic">
              {result.matched_excerpt}
            </blockquote>
            {canSeeContext && result.context_after && (
              <p className="text-xs text-texto-terciario leading-relaxed">
                {result.context_after}
              </p>
            )}
          </div>

          {/* Bloco tradução PT */}
          {translation && (
            <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 space-y-2">
              <p className="text-xs font-semibold uppercase tracking-wider text-texto-terciario">
                Tradução de referência ({formatLanguage(result.translation_language) || 'português'})
                {(result.translator ?? result.translation_edition) && (
                  <span className="normal-case font-normal ml-1">
                    — {result.translator ?? result.translation_edition}
                  </span>
                )}
              </p>
              <blockquote className="border-l-2 border-dourado/50 pl-3 text-sm text-texto-secundario leading-relaxed">
                {translation}
              </blockquote>
            </div>
          )}

          {canSeeContext && result.variant_analysis && (
            <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 space-y-2">
              <p className="text-xs font-semibold uppercase tracking-wider text-texto-terciario">
                Análise de tradução e variação textual
              </p>
              <p className="text-sm text-texto-secundario leading-relaxed">
                {result.variant_analysis}
              </p>
            </div>
          )}
        </div>
      )}

      {/* Explanation */}
      {result.explanation && (
        <div className="rounded-lg bg-fundo-card border border-fundo-borda p-4">
          <p className="text-xs font-semibold uppercase tracking-wider text-texto-terciario mb-1">
            Análise
          </p>
          <p className="text-sm text-texto-secundario leading-relaxed">
            {result.explanation}
          </p>
        </div>
      )}

      {/* Exportação acadêmica (plano catequista+) */}
      {result.status_code !== 'NAO_ENCONTRADA' && !needsReview && result.history_id && canSeeReference && (
        <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-dourado">
            Exportar referência acadêmica
          </p>
          <p className="mt-1 text-xs text-texto-terciario">
            A referência identifica a obra consultada. O laudo registra o veredito sobre a citação.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {([
              { fmt: 'bibtex' as const, label: 'BibTeX', desc: '.bib para LaTeX' },
              { fmt: 'abnt' as const, label: 'ABNT', desc: 'NBR 6023' },
              { fmt: 'ris' as const, label: 'RIS', desc: 'Zotero / Mendeley' },
            ]).map(({ fmt, label, desc }) => (
              <button
                key={fmt}
                type="button"
                onClick={() => downloadRef(fmt)}
                disabled={exportBusy !== null}
                className="flex flex-col rounded-lg border border-fundo-borda bg-fundo px-3 py-2 text-left transition-colors hover:border-dourado/40 hover:bg-dourado/5 disabled:opacity-50"
              >
                <span className="text-xs font-semibold text-texto">
                  {exportBusy === fmt ? 'Gerando…' : label}
                </span>
                <span className="mt-0.5 text-[10px] text-texto-terciario">{desc}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Teaser de exportação para quem não tem o plano */}
      {result.status_code !== 'NAO_ENCONTRADA' && !needsReview && result.history_id && !canSeeReference && (
        <div className="rounded-lg border border-fundo-borda bg-fundo-card p-4 flex items-start gap-3">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} className="w-5 h-5 text-dourado flex-shrink-0 mt-0.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3" />
          </svg>
          <div>
            <p className="text-sm font-medium text-texto mb-0.5">Exportação acadêmica (BibTeX · ABNT · RIS)</p>
            <p className="text-xs text-texto-terciario leading-relaxed">
              Gere referências para LaTeX, Zotero ou Mendeley no plano{' '}
              <Link href="/planos" className="text-dourado hover:underline">Catequista</Link>.
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
