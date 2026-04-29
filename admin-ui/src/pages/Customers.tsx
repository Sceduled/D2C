import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Search, ShieldOff, ShieldCheck, Ban, CheckCircle2 } from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import api from '@/lib/api'

export default function Customers() {
  const [lookupPhone, setLookupPhone] = useState('')
  const [lookupResult, setLookupResult] = useState<any>(null)
  const [suppressPhone, setSuppressPhone] = useState('')
  const [suppressResult, setSuppressResult] = useState('')
  const [consentPhone, setConsentPhone] = useState('')
  const [consentSource, setConsentSource] = useState('manual_admin')
  const [consentResult, setConsentResult] = useState('')
  const [revokePhone, setRevokePhone] = useState('')
  const [revokeResult, setRevokeResult] = useState('')

  async function lookup(e: React.FormEvent) {
    e.preventDefault()
    setLookupResult(null)
    try {
      const r = await api.get('/customers/lookup', { params: { phone: lookupPhone } })
      setLookupResult(r.data)
    } catch {
      setLookupResult({ error: 'Not found or invalid phone' })
    }
  }

  const suppress = useMutation({
    mutationFn: () => api.post('/phones/suppress', { phone: suppressPhone }),
    onSuccess: (r) => setSuppressResult(`Suppressed ${r.data.suppressed} sequence(s) and blacklisted.`),
  })

  const recordConsent = useMutation({
    mutationFn: () => api.post('/consent/record', { phone: consentPhone, source: consentSource }),
    onSuccess: () => setConsentResult(`Consent recorded for ${consentPhone}`),
  })

  const revokeConsent = useMutation({
    mutationFn: () => api.post('/consent/revoke', { phone: revokePhone }),
    onSuccess: () => setRevokeResult(`Consent revoked for ${revokePhone}`),
  })

  return (
    <div className="flex flex-col h-full">
      <PageHeader title="Customer Lookup" subtitle="Search, suppress, and manage consent" />
      <main className="flex-1 p-8 overflow-auto space-y-6">

        {/* Top row */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">

          {/* Phone lookup */}
          <ActionCard
            icon={Search}
            iconBg="bg-indigo-50"
            iconColor="text-indigo-600"
            title="Phone Lookup"
            desc="View profile, consent status, and active sequences."
          >
            <form onSubmit={lookup} className="flex gap-2">
              <input
                value={lookupPhone}
                onChange={e => setLookupPhone(e.target.value)}
                placeholder="+919876543210"
                required
                className="flex-1 border border-slate-200 rounded-xl px-3 py-2 text-sm focus:ring-2 focus:ring-[#6c63ff]/30 focus:border-[#6c63ff] outline-none transition-all"
              />
              <button
                type="submit"
                className="bg-gradient-to-br from-[#6c63ff] to-[#a78bfa] text-white text-sm font-bold px-5 py-2 rounded-xl hover:opacity-90 transition-opacity shadow-sm"
              >
                Look up
              </button>
            </form>
            {lookupResult && (
              <div className="mt-4 pt-4 border-t border-slate-100">
                <LookupResult data={lookupResult} />
              </div>
            )}
          </ActionCard>

          {/* Suppress */}
          <ActionCard
            icon={Ban}
            iconBg="bg-rose-50"
            iconColor="text-rose-600"
            title="Suppress Phone"
            desc="Cancels all active sequences and adds to blacklist."
          >
            <div className="flex gap-2">
              <input
                value={suppressPhone}
                onChange={e => setSuppressPhone(e.target.value)}
                placeholder="+919876543210"
                className="flex-1 border border-slate-200 rounded-xl px-3 py-2 text-sm focus:ring-2 focus:ring-rose-300 focus:border-rose-400 outline-none transition-all"
              />
              <button
                onClick={() => {
                  if (suppressPhone && confirm(`Suppress all sequences for ${suppressPhone}?`)) suppress.mutate()
                }}
                disabled={!suppressPhone || suppress.isPending}
                className="bg-gradient-to-br from-rose-500 to-rose-600 text-white text-sm font-bold px-5 py-2 rounded-xl hover:opacity-90 disabled:opacity-40 transition-opacity shadow-sm"
              >
                Suppress
              </button>
            </div>
            {suppressResult && (
              <div className="mt-3 flex items-center gap-2 text-sm text-emerald-700 bg-emerald-50 rounded-xl px-4 py-2.5 border border-emerald-100">
                <CheckCircle2 className="w-4 h-4 shrink-0" /> {suppressResult}
              </div>
            )}
          </ActionCard>
        </div>

        {/* Consent management */}
        <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-6">
          <div className="flex items-center gap-3 mb-5">
            <div className="w-9 h-9 rounded-xl bg-teal-50 flex items-center justify-center">
              <ShieldCheck className="w-4.5 h-4.5 text-teal-600" />
            </div>
            <div>
              <h2 className="text-sm font-bold text-slate-700">Consent Management</h2>
              <p className="text-xs text-slate-400">Record or revoke DPDPA consent for a phone number</p>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div>
              <label className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-2">Record Consent</label>
              <div className="flex flex-wrap gap-2 mb-2">
                <input
                  value={consentPhone}
                  onChange={e => setConsentPhone(e.target.value)}
                  placeholder="+919876543210"
                  className="border border-slate-200 rounded-xl px-3 py-2 text-sm focus:ring-2 focus:ring-teal-300 focus:border-teal-400 outline-none transition-all w-48"
                />
                <input
                  value={consentSource}
                  onChange={e => setConsentSource(e.target.value)}
                  placeholder="manual_admin"
                  className="border border-slate-200 rounded-xl px-3 py-2 text-sm focus:ring-2 focus:ring-teal-300 focus:border-teal-400 outline-none transition-all w-36"
                />
                <button
                  onClick={() => recordConsent.mutate()}
                  disabled={!consentPhone || recordConsent.isPending}
                  className="bg-gradient-to-br from-teal-500 to-emerald-600 text-white text-sm font-bold px-4 py-2 rounded-xl hover:opacity-90 disabled:opacity-40 transition-opacity shadow-sm"
                >
                  Record
                </button>
              </div>
              {consentResult && (
                <div className="flex items-center gap-2 text-sm text-emerald-700 bg-emerald-50 rounded-xl px-3 py-2 border border-emerald-100">
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" /> {consentResult}
                </div>
              )}
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-2">Revoke Consent</label>
              <div className="flex flex-wrap gap-2 mb-2">
                <input
                  value={revokePhone}
                  onChange={e => setRevokePhone(e.target.value)}
                  placeholder="+919876543210"
                  className="border border-slate-200 rounded-xl px-3 py-2 text-sm focus:ring-2 focus:ring-rose-300 focus:border-rose-400 outline-none transition-all w-48"
                />
                <button
                  onClick={() => {
                    if (revokePhone && confirm(`Revoke consent for ${revokePhone}?`)) revokeConsent.mutate()
                  }}
                  disabled={!revokePhone || revokeConsent.isPending}
                  className="bg-gradient-to-br from-rose-500 to-rose-600 text-white text-sm font-bold px-4 py-2 rounded-xl hover:opacity-90 disabled:opacity-40 transition-opacity shadow-sm"
                >
                  Revoke
                </button>
              </div>
              {revokeResult && (
                <div className="flex items-center gap-2 text-sm text-rose-700 bg-rose-50 rounded-xl px-3 py-2 border border-rose-100">
                  <ShieldOff className="w-3.5 h-3.5 shrink-0" /> {revokeResult}
                </div>
              )}
            </div>
          </div>
        </div>

      </main>
    </div>
  )
}

function ActionCard({ icon: Icon, iconBg, iconColor, title, desc, children }: {
  icon: any; iconBg: string; iconColor: string; title: string; desc: string; children: React.ReactNode
}) {
  return (
    <div className="bg-white rounded-2xl border border-slate-100 shadow-sm p-6">
      <div className="flex items-center gap-3 mb-4">
        <div className={`w-9 h-9 rounded-xl ${iconBg} flex items-center justify-center shrink-0`}>
          <Icon className={`w-4.5 h-4.5 ${iconColor}`} />
        </div>
        <div>
          <h2 className="text-sm font-bold text-slate-700">{title}</h2>
          <p className="text-xs text-slate-400">{desc}</p>
        </div>
      </div>
      {children}
    </div>
  )
}

function LookupResult({ data }: { data: any }) {
  if (data.error) return (
    <div className="text-sm text-rose-600 bg-rose-50 px-4 py-2.5 rounded-xl border border-rose-100">{data.error}</div>
  )
  const p = data.profile
  return (
    <div className="space-y-4 text-sm">
      <div className="flex gap-2 flex-wrap">
        <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${data.consent ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>
          {data.consent ? '✓ Consented' : 'No consent'}
        </span>
        <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${data.blacklisted ? 'bg-rose-100 text-rose-700' : 'bg-slate-100 text-slate-500'}`}>
          {data.blacklisted ? '✗ Blacklisted' : 'Not blacklisted'}
        </span>
        {data.active_sequence_id && (
          <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-100 text-blue-700">
            Active seq #{data.active_sequence_id}
          </span>
        )}
      </div>
      {p ? (
        <div className="divide-y divide-slate-50 border border-slate-100 rounded-xl overflow-hidden">
          {[
            ['Sessions', p.total_sessions],
            ['Purchases', p.purchase_count],
            ['Total Spent', `₹${Math.round(p.total_spent || 0)}`],
            ['Language', p.language_style],
            ['Last Seen', p.last_seen_at?.slice(0, 10)],
          ].map(([k, v]) => (
            <div key={k as string} className="flex justify-between px-4 py-2.5 hover:bg-slate-50">
              <span className="text-slate-400">{k}</span>
              <span className="font-semibold text-slate-700">{v || '—'}</span>
            </div>
          ))}
        </div>
      ) : <p className="text-slate-400 text-xs">No profile found for this number.</p>}
    </div>
  )
}
