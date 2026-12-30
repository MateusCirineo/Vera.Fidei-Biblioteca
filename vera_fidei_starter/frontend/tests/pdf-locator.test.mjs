import assert from 'node:assert/strict'
import test from 'node:test'
import { locateNearbyPage, pageLocatorQuery } from '../lib/pdfLocator.ts'

function volume(texts, numPages = 576) {
  const pages = []
  return {
    pages, numPages,
    async getPage(n) {
      pages.push(n)
      return {
        async getTextContent() {
          if (texts[n] instanceof Error) throw texts[n]
          return { items: [{ type: 'beginMarkedContent' }, ...(texts[n] ?? []).map(str => ({ str }))] }
        },
      }
    },
  }
}

const phrase = 'não lhe tirou as esperanças'

test('a indicação só é usada com uma página e fora dos modos de leitura e citação', () => {
  const params = new URLSearchParams({ page: '398', locate: phrase })
  assert.equal(pageLocatorQuery(params), phrase)
  for (const [key, val] of [['reading', '1'], ['quote', phrase], ['fallbackQuote', phrase],
    ['page', ''], ['page', '0'], ['page', '2.5'], ['locate', 'a'.repeat(301)]]) {
    const invalid = new URLSearchParams(params)
    invalid.set(key, val)
    assert.equal(pageLocatorQuery(invalid), '')
  }
})

test('confere apenas a página sugerida e as vizinhas na camada de texto do PDF', async () => {
  const pdf = volume({ 399: ['Com isso, ele lhe impôs um adiamento, mas não lhe', 'tirou as esperanças.'] })
  assert.equal(await locateNearbyPage(pdf, 398, 'NAO LHE TIROU AS ESPERANCAS'), 399)
  assert.deepEqual(pdf.pages, [398, 399, 397])
  assert.equal(await locateNearbyPage(volume({ 397: [phrase] }), 398, phrase), 397)
  assert.equal(await locateNearbyPage(volume({ 398: [phrase] }), 398, phrase), 398)
})

test('não desloca o leitor em caso de duplicidade, erro ou ausência de texto', async () => {
  for (const texts of [{}, { 400: [phrase] }, { 398: [phrase], 399: [phrase] },
    { 399: [phrase, phrase] }, { 397: new Error('página indisponível'), 399: [phrase] }]) {
    assert.equal(await locateNearbyPage(volume(texts), 398, phrase), null)
  }
})

test('não aceita palavras incompletas, omissão de negação ou aproximação entre frases', async () => {
  for (const [query, text] of [
    ['destrói a esperança', 'Ele não destrói a esperança.'],
    ['destrói a esperança', 'Ele destrói a esperanças.'],
    ['destrói a esperança', 'Ele destrói. A esperança permanece.'],
    ['destrói a esperança', 'Ele destrói a sua esperança.'],
    ['lhe tirou as esperanças', phrase],
    ['ama e faze o que quiseres com dinheiro', 'Ama e faze o que quiseres.'],
  ]) assert.equal(await locateNearbyPage(volume({ 399: [text] }), 398, query), null)
})

test('não solicita páginas fora do livro nem continua após interação do leitor', async () => {
  const pdf = volume({ 1: [phrase] }, 2)
  assert.equal(await locateNearbyPage(pdf, 3, phrase), null)
  assert.equal(await locateNearbyPage(pdf, 2, phrase), 1)
  assert.deepEqual(pdf.pages, [2, 1])
  const controller = new AbortController()
  const pending = locateNearbyPage(pdf, 1, phrase, controller.signal)
  controller.abort()
  assert.equal(await pending, null)
  assert.equal(await locateNearbyPage(pdf, 1, phrase, controller.signal), null)
  assert.deepEqual(pdf.pages, [2, 1, 1])
})
