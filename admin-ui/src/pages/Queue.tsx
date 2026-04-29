import { useQuery } from '@tanstack/react-query'
import { Clock, Skull, CheckCircle2 } from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import api from '@/lib/api'
import { shortTs } from '@/lib/utils'

export default function Queue() {
  const { data, isLoading } = useQuery({
    queryKey: ['queue'],
    queryFn: () => api.get('/queue').then(r => r.data),
    refetchInterval: 15000,
  })

  const stats = [
    {
      label: 'Pending',
      value: data?.pending ?? '—',
      icon: Clock,
      gradient: 'bg-gradient-to-br from-amber-400 to-orange-500',
      iconBg: 'bg-white/20',
      desc: 'Scheduled for retry',
    },
    {
      label: 'Dead',
      value: data?.dead ?? '—',
      icon: Skull,
      gradient: 'bg-gradient-to-br from-red-600 to-rose-700',
      iconBg: 'bg-white/20',
      desc: 'Permanently failed',
    },
    {
      label: 'Succeeded',
      value: data?.succeeded ?? '—',
      icon: CheckCircle2,
      gradient: 'bg-gradient-to-br from-emerald-400 to-teal-600',
      iconBg: 'bg-white/20',
      desc: 'Delivered successfully',
    },
  ]

  return (
    <div className="flex flex-col h-full">
      <PageHeader title="Retry Queue" subtitle="Message delivery health" />
      <main className="flex-1 p-8 overflow-auto space-y-6">

        {/* Stat cards */}
        <div className="grid grid-cols-3 gap-5">
          {stats.map(({ label, value, icon: Icon, gradient, iconBg, desc }) => (
            <div key={label} className={`relative overflow-hidden rounded-2xl p-5 text-white ${gradient} shadow-lg`}>
              <div className="absolute -top-4 -right-4 w-24 h-24 rounded-full bg-white/5" />
              <div className="absolute -bottom-6 -right-6 w-32 h-32 rounded-full bg-white/5" />
              <div className="relative flex items-start justify-between">
                <div>
                  <p className="text-xs font-medium text-white/60 uppercase tracking-widest mb-2">{label}</p>
                  <p className="text-4xl font-bold text-white">{isLoading ? '…' : value}</p>
                  <p className="text-xs text-white/50 mt-1.5">{desc}</p>
                </div>
                <div className={`w-11 h-11 rounded-xl ${iconBg} flex items-center justify-center shadow-inner`}>
                  <Icon className="w-5 h-5 text-white" />
                </div>
              </div>
            </div>
          ))}
        </div>

        {/* Dead items table */}
        {isLoading ? (
          <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-12 text-center text-slate-400 text-sm animate-pulse">Loading…</div>
        ) : data?.dead_items?.length > 0 ? (
          <div className="bg-white rounded-2xl border border-rose-100 shadow-sm overflow-hidden">
            <div className="flex items-center gap-2.5 px-6 py-4 bg-rose-50/60 border-b border-rose-100">
              <Skull className="w-4 h-4 text-rose-500" />
              <h2 className="text-sm font-bold text-rose-600">Dead Items</h2>
              <span className="ml-auto text-xs text-rose-500 bg-rose-100 px-2.5 py-0.5 rounded-full font-medium">
                {data.dead_items.length} items
              </span>
            </div>
            <table className="w-full text-sm">
              <thead className="bg-slate-50">
                <tr className="text-left text-xs text-slate-400 uppercase tracking-wider">
                  {['Phone', 'Channel', 'Step', 'Attempts', 'Created'].map(h => (
                    <th key={h} className="px-6 py-3 font-medium">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-50">
                {data.dead_items.map((item: any, i: number) => (
                  <tr key={i} className="hover:bg-rose-50/30 transition-colors">
                    <td className="px-6 py-3 font-mono text-sm text-slate-700">{item.phone}</td>
                    <td className="px-6 py-3">
                      <span className="text-xs bg-slate-100 text-slate-600 px-2 py-0.5 rounded-full">{item.channel}</span>
                    </td>
                    <td className="px-6 py-3 text-slate-500">{item.step ?? '—'}</td>
                    <td className="px-6 py-3">
                      <span className="text-xs font-semibold text-rose-600 bg-rose-50 px-2 py-0.5 rounded-full border border-rose-100">
                        {item.attempts}×
                      </span>
                    </td>
                    <td className="px-6 py-3 text-xs text-slate-400">{shortTs(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-14 text-center">
            <div className="w-12 h-12 rounded-2xl bg-emerald-50 flex items-center justify-center mx-auto mb-4">
              <CheckCircle2 className="w-6 h-6 text-emerald-500" />
            </div>
            <p className="text-slate-700 font-semibold">All clear</p>
            <p className="text-sm text-slate-400 mt-1">No dead retry items — everything is healthy.</p>
          </div>
        )}

      </main>
    </div>
  )
}
