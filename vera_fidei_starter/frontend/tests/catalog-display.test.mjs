import assert from 'node:assert/strict'
import test from 'node:test'
import { coverDesign, displayTitle } from '../lib/catalogDisplay.ts'

const books = [
  { id: 1, collection: 'PL', volume_number: 1, files: [{}], title: 'PL001', chunk_count: 20 },
  { id: 2, collection: 'PG', volume_number: 1, files: [{}], title: 'PG001', chunk_count: 25 },
  { id: 3, collection: 'TEO', volume_number: 1, title: 'Suma Teológica Volume 01 — Santo Tomás de Aquino', author: 'Santo Tomás de Aquino', edition_label: 'Loyola' },
  { id: 4, library_section: 'patristica', title: 'Sermões — Santo Agostinho', author: 'Santo Agostinho', chunk_count: 50 },
]

test('as encadernações identificam coleção e volume sem atribuir o primeiro arquivo à obra', () => {
  assert.equal(new Set(books.map(book => coverDesign(book).color)).size, 4)
  assert.equal(coverDesign(books[2]).stamp, 'VOL. 1')
  assert.equal(coverDesign({ ...books[3], files: [{ volume_number: 473 }] }).stamp, 'VERA · FIDEI')
  assert.equal(displayTitle(books[3]), 'Sermões')
  assert.equal(displayTitle({title: 'Sermões — outra edição', author: 'Santo Agostinho'}), 'Sermões — outra edição')
})
