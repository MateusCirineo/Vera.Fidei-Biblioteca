import type { Book } from '@/lib/types'
import { coverDesign } from '@/lib/catalogDisplay'
import styles from './BookCover.module.css'

/** Decorative collection binding. The link or heading carries the full catalog title. */
export default function BookCover({ book }: { book: Book }) {
  const { color, title, stamp } = coverDesign(book)
  return (
    <span aria-hidden="true" className={styles.cover} data-color={color}>
      <span className={styles.plate}>
        <span className={styles.rosette}>✧</span>
        <span className={styles.title}>{title}</span>
        <svg className={styles.emblem} viewBox="0 0 64 64" fill="none" stroke="currentColor">
          <circle cx="32" cy="32" r="29" strokeDasharray="1 2.3" strokeWidth="3" />
          <circle cx="32" cy="32" r="24" />
          <path d="M32 8Q36 25 56 32Q36 38 32 56Q27 38 8 32Q27 25 32 8Z" />
          <path d="m32 13 3 6-1 6 8-1 4 4-4 3-8-1 1 15-3 6-3-6 1-15-8 1-4-3 4-4 8 1-1-6Z" stroke="none" fill="currentColor" />
        </svg>
        <span className={styles.stamp}>{stamp}</span>
      </span>
    </span>
  )
}
