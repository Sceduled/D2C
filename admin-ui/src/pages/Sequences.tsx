import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import Badge from '@/components/Badge'
import api from '@/lib/api'
import { shortTs } from '@/lib/utils'

const STATUS_OPTIONS = ['active', 'in_conversation', 'suppressed', 'handed_off', 'opted_out']

export default function Sequences() {
  const [phone, setPhone] = useState('')
  const [status, setStatus] = useState('')
  const qc = useQueryClient()

  const { data = [], isLoading } = useQuery({
    queryKey: ['sequences', phone, status],
    queryFn: () => api.get('/sequences', { params: { phone, status } }).then(r => r.data),
  })

  const cancel = useMutation({
    mutationFn: (id: number) => api.post(`/sequences/${id}/cancel`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['sequences'] }),
  })

  return (
    <div className="flex flex-col h-full">
      <PageHeader
        title="Sequences"
        subtitle={`${data.length} result${data.length !== 1 ? 's' : ''}`}
      />
      <main className="flex-1 p-8 overflow-auto space-y-5">

        {/* Filters */}
        <div className="bg-white rounded-2xl border border-slate-100 shadow-sm px-5 py-4 flex flex-wrap gap-4 items-end">
          <div>
            <label className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1.5">Phone</label>
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-400" />
              <input
                value={phone}
                onChange={e => setPhone(e.target.value)}
                placeholder="+919..."
                className="border border-slate-200 rounded-xl pl-8 pr-3 py-2 text-sm w-48 focus:ring-2 focus:ring-[#6c63ff]/30 focus:border-[#6c63ff] outline-none transition-all"
              />
              {phone && (
                <button onClick={() => setPhone('')} className="absolute right-2.5 top-1/2 -translate-y-1/2">
                  <X className="w-3.5 h-3.5 text-slate-400 hover:text-slate-600" />
                </button>
              )}
            </div>
          </div>

          <div>
            <label className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1.5">Status</label>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => setStatus('')}
                className={`text-xs px-3 py-1.5 rounded-xl font-medium transition-all border ${status === '' ? 'bg-[#6c63ff] text-white border-[#6c63ff] shadow-sm' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300'}`}
              >
                All
              </button>
              {STATUS_OPTIONS.map(s => (
                <button
                  key={s}
                  onClick={() => setStatus(s === status ? '' : s)}
                  className={`text-xs px-3 py-1.5 rounded-xl font-medium transition-all border ${status === s ? 'bg-[#6c63ff] text-white border-[#6c63ff] shadow-sm' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300'}`}
                >
                  {s.replace(/_/g, ' ')}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Table */}
        <div className="bg-white rounded-2xl border border-slate-100 shadow-sm overflow-hidden">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-slate-50 text-left text-xs text-slate-400 uppercase tracking-wider border-b border-slate-100">
                {['ID', 'Customer', 'Phone', 'Status', 'Variant', 'Created', ''].map((h, i) => (
                  <th key={i} className="px-5 py-3.5 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-50">
              {isLoading ? (
                [...Array(8)].map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    {[...Array(7)].map((_, j) => (
                      <td key={j} className="px-5 py-3.5">
                        <div className="h-3 bg-slate-100 rounded-full" style={{ width: `${60 + Math.random() * 40}%` }} />
                      </td>
                    ))}
                  </tr>
                ))
              ) : data.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-5 py-14 text-center">
                    <p className="text-slate-500 font-medium">No sequences found</p>
                    <p className="text-xs text-slate-400 mt-1">Try adjusting your filters</p>
                  </td>
                </tr>
              ) : data.map((seq: any) => (
                <tr key={seq.id} className="hover:bg-slate-50/70 transition-colors group">
                  <td className="px-5 py-3.5">
                    <span className="font-mono text-xs text-slate-400 bg-slate-50 px-2 py-0.5 rounded-lg border border-slate-100">
                      #{seq.id}
                    </span>
                  </td>
                  <td className="px-5 py-3.5 font-medium text-slate-800">{seq.name || '—'}</td>
                  <td className="px-5 py-3.5 font-mono text-xs text-slate-500">{seq.phone || '—'}</td>
                  <td className="px-5 py-3.5"><Badge status={seq.status} /></td>
                  <td className="px-5 py-3.5">
                    <span className="text-xs text-slate-500 bg-slate-50 px-2 py-0.5 rounded-lg border border-slate-100">
                      {seq.variant || 'control'}
                    </span>
                  </td>
                  <td className="px-5 py-3.5 text-xs text-slate-400">{shortTs(seq.created_at)}</td>
                  <td className="px-5 py-3.5">
                    {['active', 'in_conversation'].includes(seq.status) ? (
                      <button
                        onClick={() => {
                          if (confirm(`Cancel sequence #${seq.id}?`)) cancel.mutate(seq.id)
                        }}
                        className="text-xs text-rose-600 hover:text-white font-semibold border border-rose-200 hover:bg-rose-500 hover:border-rose-500 px-3 py-1.5 rounded-xl transition-all opacity-0 group-hover:opacity-100"
                      >
                        Cancel
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

      </main>
    </div>
  )
}
