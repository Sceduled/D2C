import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Search, ShoppingBag, DollarSign, BarChart2,
  Phone, ShieldCheck, Ban, MessageSquare, Zap,
  ChevronRight,
} from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import Badge from '@/components/Badge'
import api from '@/lib/api'
import { fmt, shortDate, shortTs, cn } from '@/lib/utils'

function initials(name: string | null, phone: string) {
  if (name) {
    const parts = name.trim().split(' ')
    return parts.length >= 2
      ? (parts[0][0] + parts[1][0]).toUpperCase()
      : name.slice(0, 2).toUpperCase()
  }
  return phone.slice(-2)
}

const AVATAR_GRADIENTS = [
  'from-violet-500 to-purple-600',
  'from-blue-500 to-indigo-600',
  'from-emerald-500 to-teal-600',
  'from-rose-500 to-pink-600',
  'from-amber-400 to-orange-500',
  'from-sky-400 to-cyan-600',
]
function avatarGradient(phone: string) {
  const n = phone.split('').reduce((a, c) => a + c.charCodeAt(0), 0)
  return AVATAR_GRADIENTS[n % AVATAR_GRADIENTS.length]
}

export default function CRM() {
  const [search, setSearch] = useState('')
  const [selectedPhone, setSelectedPhone] = useState<string | null>(null)

  const { data: customers = [], isLoading } = useQuery({
    queryKey: ['crm', search],
    queryFn: () => api.get('/crm', { params: { search } }).then(r => r.data),
  })

  const { data: profile } = useQuery({
    queryKey: ['crm-profile', selectedPhone],
    queryFn: () => api.get('/crm/profile', { params: { phone: selectedPhone } }).then(r => r.data),
    enabled: !!selectedPhone,
  })

  return (
    <div className="flex flex-col h-full">
      <PageHeader title="CRM" subtitle={`${customers.length} customers`} />
      <div className="flex flex-1 min-h-0">

        {/* LEFT: customer list */}
        <div className="w-80 shrink-0 border-r border-slate-100 bg-white flex flex-col">
          {/* Search */}
          <div className="px-4 py-3 border-b border-slate-100">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-400" />
              <input
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search name or phone…"
                className="w-full border border-slate-200 rounded-xl pl-8 pr-3 py-2 text-xs focus:ring-2 focus:ring-[#6c63ff]/30 focus:border-[#6c63ff] outline-none transition-all"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto">
            {isLoading && (
              <div className="space-y-0">
                {[...Array(6)].map((_, i) => (
                  <div key={i} className="px-4 py-3 border-b border-slate-50 animate-pulse flex items-center gap-3">
                    <div className="w-9 h-9 rounded-full bg-slate-200 shrink-0" />
                    <div className="flex-1">
                      <div className="h-3 bg-slate-200 rounded-full w-3/4 mb-2" />
                      <div className="h-2.5 bg-slate-100 rounded-full w-1/2" />
                    </div>
                  </div>
                ))}
              </div>
            )}
            {!isLoading && customers.length === 0 && (
              <div className="px-4 py-16 text-center text-slate-400">
                <Search className="w-8 h-8 mx-auto mb-3 text-slate-200" />
                <p className="text-sm font-medium">No customers found</p>
                <p className="text-xs mt-1">Try a different search</p>
              </div>
            )}
            {customers.map((c: any) => {
              const isSelected = selectedPhone === c.phone
              const grad = avatarGradient(c.phone)
              return (
                <div
                  key={c.phone}
                  onClick={() => setSelectedPhone(c.phone)}
                  className={cn(
                    'flex items-center gap-3 px-4 py-3 cursor-pointer transition-all border-b border-slate-50 hover:bg-slate-50',
                    isSelected && 'bg-[#6c63ff]/5 border-l-2 border-l-[#6c63ff]'
                  )}
                >
                  {/* Avatar */}
                  <div className={`w-9 h-9 rounded-full bg-gradient-to-br ${grad} flex items-center justify-center shrink-0 shadow-sm`}>
                    <span className="text-xs font-bold text-white">{initials(c.name, c.phone)}</span>
                  </div>

                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-semibold text-slate-800 text-xs truncate">{c.name || c.phone}</span>
                      {c.is_blacklisted
                        ? <span className="text-[10px] font-medium text-rose-600 bg-rose-50 px-1.5 py-0.5 rounded-full shrink-0">Blocked</span>
                        : c.purchase_count > 0
                          ? <span className="text-[10px] font-medium text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded-full shrink-0">Buyer</span>
                          : c.has_consent
                            ? <span className="text-[10px] font-medium text-blue-700 bg-blue-50 px-1.5 py-0.5 rounded-full shrink-0">Opted in</span>
                            : null}
                    </div>
                    {c.name && <p className="text-[10px] font-mono text-slate-400 mt-0.5 truncate">{c.phone}</p>}
                    <div className="flex gap-2 mt-0.5 text-[10px] text-slate-400">
                      <span>{c.purchase_count} buy</span>
                      <span>·</span>
                      <span>₹{fmt(c.total_spent || 0)}</span>
                      <span>·</span>
                      <span>{shortDate(c.last_seen_at)}</span>
                    </div>
                  </div>

                  <ChevronRight className={cn('w-3.5 h-3.5 text-slate-300 shrink-0 transition-colors', isSelected && 'text-[#6c63ff]')} />
                </div>
              )
            })}
          </div>
        </div>

        {/* RIGHT: profile detail */}
        <div className="flex-1 overflow-y-auto bg-slate-50/80">
          {!selectedPhone ? (
            <div className="flex flex-col items-center justify-center h-full text-slate-400 gap-4">
              <div className="w-16 h-16 rounded-2xl bg-white border border-slate-100 shadow-sm flex items-center justify-center">
                <BarChart2 className="w-7 h-7 text-slate-300" />
              </div>
              <div className="text-center">
                <p className="text-sm font-semibold text-slate-500">Select a customer</p>
                <p className="text-xs mt-1">Full profile, purchase history, and signals</p>
              </div>
            </div>
          ) : !profile ? (
            <div className="flex items-center justify-center h-full text-slate-400 text-sm">
              <div className="flex flex-col items-center gap-3">
                <div className="w-8 h-8 border-2 border-[#6c63ff]/30 border-t-[#6c63ff] rounded-full animate-spin" />
                <span className="text-xs">Loading profile…</span>
              </div>
            </div>
          ) : (
            <ProfileDetail data={profile} />
          )}
        </div>
      </div>
    </div>
  )
}

function ProfileDetail({ data }: { data: any }) {
  const p = data.profile
  const grad = avatarGradient(p.phone)

  return (
    <div className="max-w-3xl mx-auto p-6 space-y-5">
      {/* Hero header */}
      <div className={`rounded-2xl bg-gradient-to-br ${grad} p-6 text-white shadow-lg relative overflow-hidden`}>
        <div className="absolute -top-6 -right-6 w-32 h-32 rounded-full bg-white/5" />
        <div className="absolute -bottom-8 right-8 w-40 h-40 rounded-full bg-white/5" />
        <div className="relative flex items-start gap-5">
          {/* Big avatar */}
          <div className="w-16 h-16 rounded-2xl bg-white/20 flex items-center justify-center text-2xl font-black shadow-inner shrink-0">
            {initials(p.name, p.phone)}
          </div>
          <div className="flex-1 min-w-0">
            <h2 className="text-xl font-bold text-white truncate">{p.name || p.phone}</h2>
            {p.name && <p className="font-mono text-sm text-white/60 mt-0.5">{p.phone}</p>}
            <div className="flex flex-wrap gap-2 mt-3">
              {data.blacklisted && (
                <span className="flex items-center gap-1 text-xs font-semibold bg-white/15 px-2.5 py-1 rounded-full">
                  <Ban className="w-3 h-3" /> Blacklisted · {data.blacklisted.reason}
                </span>
              )}
              {data.consent ? (
                <span className="flex items-center gap-1 text-xs font-semibold bg-white/15 px-2.5 py-1 rounded-full">
                  <ShieldCheck className="w-3 h-3" /> Consented · {data.consent.source}
                </span>
              ) : (
                <span className="flex items-center gap-1 text-xs font-semibold bg-white/10 px-2.5 py-1 rounded-full opacity-70">
                  No consent
                </span>
              )}
              {p.language_style && (
                <span className="text-xs font-semibold bg-white/15 px-2.5 py-1 rounded-full">
                  {p.language_style}
                </span>
              )}
            </div>
          </div>
          <div className="text-right text-xs text-white/50 shrink-0">
            <p>First seen</p>
            <p className="text-white/80 font-medium">{shortDate(p.created_at)}</p>
            <p className="mt-2">Last seen</p>
            <p className="text-white/80 font-medium">{shortDate(p.last_seen_at)}</p>
          </div>
        </div>
      </div>

      {/* KPI row */}
      <div className="grid grid-cols-3 gap-4">
        <KpiCard
          icon={ShoppingBag}
          iconColor="text-emerald-600"
          iconBg="bg-emerald-50"
          value={p.purchase_count}
          label="Purchases"
        />
        <KpiCard
          icon={DollarSign}
          iconColor="text-indigo-600"
          iconBg="bg-indigo-50"
          value={`₹${fmt(p.total_spent || 0)}`}
          label="Total Spent"
        />
        <KpiCard
          icon={BarChart2}
          iconColor="text-violet-600"
          iconBg="bg-violet-50"
          value={p.total_sessions}
          label="Sessions"
        />
      </div>

      {/* Content cards */}
      <div className="grid grid-cols-2 gap-4">
        <InfoCard title="Product History" icon={ShoppingBag}>
          {p.product_history?.length ? (
            <div className="flex flex-wrap gap-1.5">
              {p.product_history.map((item: string, i: number) => (
                <span key={i} className="text-xs bg-indigo-50 text-indigo-700 px-2.5 py-1 rounded-full font-medium border border-indigo-100">{item}</span>
              ))}
            </div>
          ) : <Empty />}
        </InfoCard>
        <InfoCard title="Objections Seen" icon={MessageSquare}>
          {p.objections_seen?.length ? (
            <div className="flex flex-wrap gap-1.5">
              {p.objections_seen.map((obj: string, i: number) => (
                <span key={i} className="text-xs bg-amber-50 text-amber-700 px-2.5 py-1 rounded-full font-medium border border-amber-100">{obj}</span>
              ))}
            </div>
          ) : <Empty />}
        </InfoCard>
        <InfoCard title="What Worked">
          <p className="text-sm text-slate-600 leading-relaxed">{p.what_worked || '—'}</p>
        </InfoCard>
        <InfoCard title="What Didn't Work">
          <p className="text-sm text-slate-600 leading-relaxed">{p.what_didnt_work || '—'}</p>
        </InfoCard>
      </div>

      {p.last_session_brief && (
        <InfoCard title="Last Session Brief">
          <p className="text-sm text-slate-600 whitespace-pre-wrap leading-relaxed">{p.last_session_brief}</p>
        </InfoCard>
      )}

      {p.sentiment_log?.length > 0 && (
        <InfoCard title="Sentiment Log">
          <div className="flex flex-wrap gap-1.5">
            {p.sentiment_log.map((s: string, i: number) => (
              <span key={i} className="text-xs px-2.5 py-1 rounded-full bg-violet-50 text-violet-700 font-medium border border-violet-100">{s}</span>
            ))}
          </div>
        </InfoCard>
      )}

      {data.signals?.length > 0 && (
        <div className="bg-white rounded-2xl border border-amber-100 shadow-sm overflow-hidden">
          <div className="flex items-center gap-2 px-5 py-3.5 bg-amber-50/60 border-b border-amber-100">
            <Zap className="w-4 h-4 text-amber-500" />
            <h3 className="text-xs font-bold text-amber-700 uppercase tracking-wider">Hot Lead Signals</h3>
          </div>
          <div className="divide-y divide-slate-50">
            {data.signals.map((sig: any, i: number) => (
              <div key={i} className="flex items-start gap-3 px-5 py-3">
                <span className="text-[10px] font-semibold bg-amber-100 text-amber-700 px-2 py-0.5 rounded shrink-0 mt-0.5 uppercase">{sig.source || 'wa'}</span>
                <span className="text-sm text-slate-700 flex-1 leading-relaxed">{sig.signal_text}</span>
                <span className="text-xs text-slate-300 shrink-0">{shortDate(sig.detected_at)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {data.sequences?.length > 0 && (
        <InfoCard title="Sequences">
          <div className="divide-y divide-slate-50 -mx-5 -mb-4">
            {data.sequences.map((seq: any) => (
              <div key={seq.id} className="flex items-center justify-between px-5 py-2.5">
                <div className="flex items-center gap-2.5">
                  <span className="font-mono text-[10px] text-indigo-500 bg-indigo-50 px-1.5 py-0.5 rounded">#{seq.id}</span>
                  <Badge status={seq.status} />
                  <span className="text-xs text-slate-500">{seq.intent_event || '—'}</span>
                </div>
                <span className="text-xs text-slate-400">{shortDate(seq.created_at)}</span>
              </div>
            ))}
          </div>
        </InfoCard>
      )}

      {data.voice_calls?.length > 0 && (
        <InfoCard title="Voice Calls" icon={Phone}>
          <div className="space-y-3">
            {data.voice_calls.map((call: any, i: number) => (
              <div key={i} className="border border-slate-100 rounded-xl p-3.5">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-xs font-mono text-slate-400">{call.call_id?.slice(0, 20)}…</span>
                  <Badge status={call.status} />
                </div>
                {call.summary && (
                  <p className="text-xs text-slate-600 bg-slate-50 rounded-lg px-3 py-2 leading-relaxed">{call.summary}</p>
                )}
                {call.transcript && (
                  <details className="mt-2">
                    <summary className="text-xs text-indigo-500 cursor-pointer hover:text-indigo-700 font-medium">Show transcript</summary>
                    <pre className="text-xs text-slate-500 mt-2 whitespace-pre-wrap bg-slate-50 rounded-lg px-3 py-2 max-h-48 overflow-y-auto leading-relaxed">{call.transcript}</pre>
                  </details>
                )}
                <p className="text-[10px] text-slate-300 mt-2">{shortTs(call.created_at)}</p>
              </div>
            ))}
          </div>
        </InfoCard>
      )}

      {data.handoffs?.length > 0 && (
        <InfoCard title="Human Handoffs">
          <div className="divide-y divide-slate-50 -mx-5 -mb-4">
            {data.handoffs.map((h: any, i: number) => (
              <div key={i} className="px-5 py-3">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-semibold text-amber-700 bg-amber-50 px-2 py-0.5 rounded-full">"{h.trigger_phrase}"</span>
                  <span className="text-xs text-slate-400">{shortTs(h.created_at)}</span>
                </div>
                {h.conversation_brief && (
                  <p className="text-xs text-slate-500 leading-relaxed mt-1">{h.conversation_brief}</p>
                )}
              </div>
            ))}
          </div>
        </InfoCard>
      )}

    </div>
  )
}

function KpiCard({ icon: Icon, iconColor, iconBg, value, label }: {
  icon: any; iconColor: string; iconBg: string; value: any; label: string
}) {
  return (
    <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-4 flex items-center gap-4">
      <div className={`w-11 h-11 rounded-xl ${iconBg} flex items-center justify-center shrink-0`}>
        <Icon className={`w-5 h-5 ${iconColor}`} />
      </div>
      <div>
        <p className="text-2xl font-bold text-slate-800">{value}</p>
        <p className="text-xs text-slate-400 uppercase tracking-wider mt-0.5">{label}</p>
      </div>
    </div>
  )
}

function InfoCard({ title, icon: Icon, children }: {
  title: string; icon?: any; children: React.ReactNode
}) {
  return (
    <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-5">
      <div className="flex items-center gap-2 mb-3">
        {Icon && <Icon className="w-3.5 h-3.5 text-slate-400" />}
        <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider">{title}</h3>
      </div>
      {children}
    </div>
  )
}

function Empty() {
  return <p className="text-xs text-slate-300 italic">None recorded</p>
}
