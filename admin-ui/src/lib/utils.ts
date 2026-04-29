import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function fmt(n: number, prefix = '') {
  return `${prefix}${new Intl.NumberFormat('en-IN').format(Math.round(n))}`
}

export function shortDate(s?: string | null) {
  return s ? s.slice(0, 10) : '—'
}

export function shortTs(s?: string | null) {
  return s ? s.slice(0, 16).replace('T', ' ') : '—'
}
