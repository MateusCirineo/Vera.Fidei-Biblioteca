import type { StatusCode } from '@/lib/types'

const config: Record<
  StatusCode,
  { bg: string; text: string; label: string }
> = {
  CONFIRMADA_EXATA: {
    bg: 'bg-green-900/40',
    text: 'text-green-300',
    label: 'Confirmada',
  },
  TEXTO_DIVERGENTE: {
    bg: 'bg-red-900/40',
    text: 'text-red-300',
    label: 'Texto divergente',
  },
  AUTORIA_NAO_CONFIRMADA: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Autoria não confirmada',
  },
  CITADA_EM_TEXTO_SECUNDARIO: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Citada em texto secundário',
  },
  CITADA_POR_OUTRO_AUTOR: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Citada por outro autor',
  },
  ATRIBUICAO_NAO_VERIFICAVEL: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Atribuição não verificável',
  },
  CORRESPONDENCIA_FORTE: {
    bg: 'bg-blue-900/40',
    text: 'text-blue-300',
    label: 'Forte correspondência',
  },
  ATRIBUICAO_DUVIDOSA: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Atribuição duvidosa',
  },
  TRADUCAO_FIEL: {
    bg: 'bg-green-900/40',
    text: 'text-green-300',
    label: 'Coincide com a tradução consultada',
  },
  TRADUCAO_IMPRECISA: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Tradução imprecisa',
  },
  REVISAO_NECESSARIA: {
    bg: 'bg-amber-900/40',
    text: 'text-amber-300',
    label: 'Revisão necessária',
  },
  PARAFRASE_PLAUSIVEL: {
    bg: 'bg-orange-900/40',
    text: 'text-orange-300',
    label: 'Paráfrase plausível',
  },
  NAO_ENCONTRADA: {
    bg: 'bg-red-900/40',
    text: 'text-red-300',
    label: 'Não encontrada',
  },
}

export default function StatusBadge({
  code,
  confidence,
  fallbackLabel,
}: {
  code: StatusCode
  confidence: string
  fallbackLabel?: string
}) {
  const { bg, text, label } = Object.hasOwn(config, code) ? config[code] : {
    bg: 'bg-fundo-borda',
    text: 'text-texto',
    label: fallbackLabel || 'Resultado da verificação',
  }
  return (
    <div className="flex items-center gap-3 flex-wrap">
      <span
        className={`inline-flex items-center rounded-full px-3 py-1 text-sm font-medium ${bg} ${text}`}
      >
        {label}
      </span>
      <span className="text-sm text-texto-secundario">
        Confiança:{' '}
        <span className="text-texto font-medium">{confidence}</span>
      </span>
    </div>
  )
}
