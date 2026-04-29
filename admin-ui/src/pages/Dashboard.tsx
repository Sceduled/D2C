import { useQuery } from '@tanstack/react-query'
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, Cell } from 'recharts'
import {
  Activity, CheckCircle2, Ban, MessageSquare,
  Send, AlertTriangle, Skull, ShieldCheck,
} from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import StatCard from '@/components/StatCard'
import api from '@/lib/api'
import { shortTs } from '@/lib/utils'

export default function Dashboard() {
  const { data, isLoading } = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => api.get('/dashboard').then(r => r.data),
    refetchInterval: 30000,
  })

  const s = data || {}
  const chartData = [
    { name: 'Active', value: s.active || 0, color: '#10b981' },
    { name: 'Recovered', value: s.suppressed || 0, color: '#6c63ff' },
    { name: 'Opted Out', value: s.opted_out || 0, color: '#f43f5e' },
    { name: 'In Conv.', value: s.in_conversation || 0, color: '#3b82f6' },
  ]

  return (
    <div className="flex flex-col h-full">
      <PageHeader
        title="Overview"
        subtitle="Real-time performance snapshot"
      />
      <main className="flex-1 p-8 overflow-auto space-y-6">

        {isLoading ? <SkeletonGrid /> : (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-5">
              <StatCard
                label="Total Sequences"
                value={s.total_sequences ?? 0}
                icon={Activity}
                gradient="bg-gradient-to-br from-violet-500 to-purple-700"
                iconBg="bg-white/20"
              />
              <StatCard
                label="Active"
                value={s.active ?? 0}
                icon={CheckCircle2}
                gradient="bg-gradient-to-br from-emerald-400 to-teal-600"
                iconBg="bg-white/20"
                change="Currently running"
              />
              <StatCard
                label="Recovered"
                value={s.suppressed ?? 0}
                icon={ShieldCheck}
                gradient="bg-gradient-to-br from-blue-500 to-indigo-600"
                iconBg="bg-white/20"
                change="Completed successfully"
              />
              <StatCard
                label="Opted Out"
                value={s.opted_out ?? 0}
                icon={Ban}
                gradient="bg-gradient-to-br from-rose-500 to-pink-600"
                iconBg="bg-white/20"
              />
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-5">
              <StatCard
                label="Messages Sent"
                value={s.messages_sent ?? 0}
                icon={Send}
                gradient="bg-gradient-to-br from-sky-400 to-cyan-600"
                iconBg="bg-white/20"
              />
              <StatCard
                label="In Conversation"
                value={s.in_conversation ?? 0}
                icon={MessageSquare}
                gradient="bg-gradient-to-br from-amber-400 to-orange-500"
                iconBg="bg-white/20"
                change="AI handling now"
              />
              <StatCard
                label="Retry Dead"
                value={s.retry_dead ?? 0}
                icon={Skull}
                gradient="bg-gradient-to-br from-red-600 to-rose-700"
                iconBg="bg-white/20"
                change="Needs attention"
              />
              <StatCard
                label="Retry Pending"
                value={s.retry_pending ?? 0}
                icon={AlertTriangle}
                gradient="bg-gradient-to-br from-slate-500 to-slate-700"
                iconBg="bg-white/20"
              />
            </div>
          </>
        )}

        {/* Chart */}
        <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-6">
          <div className="flex items-center justify-between mb-6">
            <div>
              <h2 className="text-sm font-bold text-slate-700">Sequence Status Breakdown</h2>
              <p className="text-xs text-slate-400 mt-0.5">Distribution across all sequences</p>
            </div>
            <div className="flex items-center gap-3">
              {chartData.map(d => (
                <div key={d.name} className="flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full" style={{ background: d.color }} />
                  <span className="text-xs text-slate-500">{d.name}</span>
                </div>
              ))}
            </div>
          </div>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={chartData} barSize={52} barGap={8}>
              <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
              <YAxis tick={{ fontSize: 12, fill: '#94a3b8' }} axisLine={false} tickLine={false} width={36} />
              <Tooltip
                contentStyle={{ borderRadius: 12, border: '1px solid #e2e8f0', fontSize: 13, boxShadow: '0 4px 16px rgba(0,0,0,0.08)' }}
                cursor={{ fill: '#f8fafc', radius: 8 }}
              />
              <Bar dataKey="value" radius={[8, 8, 0, 0]}>
                {chartData.map((entry, i) => (
                  <Cell key={i} fill={entry.color} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>

        {/* Dead retry items */}
        {s.dead_items?.length > 0 && (
          <div className="bg-white rounded-2xl border border-rose-100 shadow-sm overflow-hidden">
            <div className="flex items-center gap-2 px-6 py-4 border-b border-rose-50 bg-rose-50/50">
              <Skull className="w-4 h-4 text-rose-500" />
              <h2 className="text-sm font-bold text-rose-600">Dead Retry Items</h2>
              <span className="ml-auto text-xs text-rose-400 bg-rose-100 px-2 py-0.5 rounded-full">{s.dead_items.length}</span>
            </div>
            <div className="divide-y divide-slate-50">
              {s.dead_items.map((item: any, i: number) => (
                <div key={i} className="flex items-center justify-between px-6 py-3 hover:bg-rose-50/30 transition-colors">
                  <span className="font-mono text-sm text-slate-700">{item.phone}</span>
                  <span className="text-xs text-slate-500 bg-slate-50 px-2.5 py-1 rounded-full border border-slate-100">
                    {item.channel} · attempt {item.attempts}
                  </span>
                  <span className="text-xs text-rose-400">{shortTs(item.created_at)}</span>
                </div>
              ))}
            </div>
          </div>
        )}

      </main>
    </div>
  )
}

function SkeletonGrid() {
  return (
    <>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-5">
        {[...Array(4)].map((_, i) => (
          <div key={i} className="h-28 rounded-2xl bg-gradient-to-br from-slate-200 to-slate-300 animate-pulse" />
        ))}
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-5">
        {[...Array(4)].map((_, i) => (
          <div key={i} className="h-28 rounded-2xl bg-gradient-to-br from-slate-200 to-slate-300 animate-pulse" />
        ))}
      </div>
    </>
  )
}
