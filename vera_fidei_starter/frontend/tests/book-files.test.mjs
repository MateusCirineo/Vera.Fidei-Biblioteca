import assert from 'node:assert/strict'
import test from 'node:test'
import { indexBookFiles, pageOfBookFiles } from '../lib/bookFiles.ts'

const files = Array.from({ length: 544 }, (_, i) => ({
  id: i + 4214,
  volume_number: i + 1,
  original_filename: i === 286
    ? 'Sermão 287 (Jesus Cristo e São João Batista).pdf'
    : `Sermão ${String(i + 1).padStart(3, '0')} (Título de exemplo).PDF`,
})).reverse()

test('a ficha ordena e limita os 544 arquivos, mantendo os identificadores originais', () => {
  const index = indexBookFiles(files)
  const first = pageOfBookFiles(index, '', 1)
  assert.equal(first.total, 544)
  assert.equal(first.items.length, 10)
  assert.equal(first.items[0].file.volume_number, 1)
  assert.equal(first.items[0].file, files.at(-1))
  const last = pageOfBookFiles(index, '', 55)
  assert.equal(last.items.length, 4)
  assert.equal(last.items.at(-1).file, files[0])
  assert.equal(pageOfBookFiles(index, 'inexistente', 1).total, 0)
})

test('a busca por título ou número percorre inclusive páginas não exibidas', () => {
  const index = indexBookFiles(files)
  for (const query of ['287', 'Sermão nº 287', 'sermao 0287', 'SAO joao', 'batista Jesus']) {
    const match = pageOfBookFiles(index, query, 1)
    assert.equal(match.total, 1, query)
    assert.equal(match.items[0].file.volume_number, 287)
    assert.equal(match.items[0].label, 'Sermão 287')
    assert.equal(match.items[0].title, 'Jesus Cristo e São João Batista')
  }
  assert.equal(pageOfBookFiles(index, '2', 1).total, 1)
})

test('a ficha conserva títulos, numerações alternativas e a página do volume-fonte', () => {
  const index = indexBookFiles([
    { id: 1, volume_number: 473, original_filename: 'Sermão 473 (30) (A penitência III).pdf' },
    { id: 2, volume_number: 5, original_filename: 'PG005.PDF', start_page: 351, is_source_alias: true },
    { id: 3, volume_number: null, original_filename: 'Sermão aos Fiéis da Igreja de Cesareia.pdf' },
    { id: 4, volume_number: 23, original_filename: 'Cartas inéditas.Pdf' },
  ])
  const [sermon] = pageOfBookFiles(index, 'penitencia', 1).items
  assert.equal(sermon.label, 'Sermão 473 (30)')
  assert.equal(sermon.title, 'A penitência III')
  const [volume] = pageOfBookFiles(index, 'PG005', 1).items
  assert.equal(volume.file.start_page, 351)
  assert.equal(volume.title, 'PG005')
  assert.equal(pageOfBookFiles(index, 'fieis', 1).items[0].title, 'Sermão aos Fiéis da Igreja de Cesareia')
  assert.equal(pageOfBookFiles(index, 'vol 23', 1).items[0].title, 'Cartas inéditas')
})
