import { cn } from '@/lib/utils'

const variants: Record<string, string> = {
  active: 'bg-emerald-100 text-emerald-700',
  in_conversation: 'bg-blue-100 text-blue-700',
  handed_off: 'bg-amber-100 text-amber-700',
  suppressed: 'bg-indigo-100 text-indigo-700',
  opted_out: 'bg-rose-100 text-rose-600',
  pending: 'bg-amber-100 text-amber-700',
  dead: 'bg-rose-100 text-rose-700',
  succeeded: 'bg-emerald-100 text-emerald-700',
  ended: 'bg-emerald-100 text-emerald-700',
  initiated: 'bg-blue-100 text-blue-700',
  failed: 'bg-rose-100 text-rose-600',
  default: 'bg-slate-100 text-slate-500',
}

export default function Badge({ label, status }: { label?: string; status?: string }) {
  const key = status || label || 'default'
  const cls = variants[key] || variants.default
  return (
    <span className={cn('text-xs px-2 py-0.5 rounded-full font-medium', cls)}>
      {(label || status || '').replace(/_/g, ' ')}
    </span>
  )
}
