import { useState, useRef, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Send, MessageSquare, Filter } from 'lucide-react'
import PageHeader from '@/components/PageHeader'
import Badge from '@/components/Badge'
import api from '@/lib/api'
import { shortTs, cn } from '@/lib/utils'

const STATUS_OPTS = ['in_conversation', 'handed_off', 'active', 'suppressed', 'opted_out']

export default function Conversations() {
  const [status, setStatus] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [reply, setReply] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const qc = useQueryClient()

  const { data: convos = [] } = useQuery({
    queryKey: ['conversations', status],
    queryFn: () => api.get('/conversations', { params: { status } }).then(r => r.data),
    refetchInterval: 8000,
  })

  const { data: thread } = useQuery({
    queryKey: ['thread', selectedId],
    queryFn: () => api.get(`/conversations/${selectedId}/thread`).then(r => r.data),
    enabled: !!selectedId,
    refetchInterval: () => {
      const el = scrollRef.current
      if (!el) return 5000
      const dist = el.scrollHeight - el.scrollTop - el.clientHeight
      return dist > 80 ? false : 5000
    },
  })

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const dist = el.scrollHeight - el.scrollTop - el.clientHeight
    if (dist < 80) el.scrollTop = el.scrollHeight
  }, [thread?.timeline?.length])

  const sendReply = useMutation({
    mutationFn: () => api.post(`/conversations/${selectedId}/reply`, { message: reply }),
    onSuccess: () => {
      setReply('')
      qc.invalidateQueries({ queryKey: ['thread', selectedId] })
    },
  })

  const seq = thread?.seq

  return (
    <div className="flex flex-col h-full">
      <PageHeader title="Conversations" subtitle={`${convos.length} active`} />
      <div className="flex flex-1 min-h-0">

        {/* LEFT: conversation list */}
        <div className="w-80 shrink-0 border-r border-slate-100 bg-white flex flex-col">
          {/* Filter */}
          <div className="px-4 py-3 border-b border-slate-100">
            <div className="flex items-center gap-1.5 mb-2">
              <Filter className="w-3 h-3 text-slate-400" />
              <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Filter</span>
            </div>
            <select
              value={status}
              onChange={e => setStatus(e.target.value)}
              className="w-full border border-slate-200 rounded-xl px-3 py-2 text-xs focus:ring-2 focus:ring-[#6c63ff]/30 focus:border-[#6c63ff] outline-none transition-all"
            >
              <option value="">All statuses</option>
              {STATUS_OPTS.map(s => (
                <option key={s} value={s}>{s.replace(/_/g, ' ')}</option>
              ))}
            </select>
          </div>

          <div className="flex-1 overflow-y-auto">
            {convos.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-16 text-slate-400">
                <MessageSquare className="w-8 h-8 mb-3 text-slate-200" />
                <p className="text-sm font-medium">No conversations</p>
                <p className="text-xs mt-1">Try a different filter</p>
              </div>
            ) : convos.map((c: any) => {
              const isSelected = selectedId === c.id
              return (
                <div
                  key={c.id}
                  onClick={() => setSelectedId(c.id)}
                  className={cn(
                    'flex flex-col px-4 py-3 cursor-pointer transition-all border-b border-slate-50 hover:bg-slate-50',
                    isSelected && 'bg-[#6c63ff]/5 border-l-2 border-l-[#6c63ff]'
                  )}
                >
                  <div className="flex items-center justify-between gap-2 mb-0.5">
                    <span className="font-semibold text-slate-800 text-xs truncate">{c.name || c.phone}</span>
                    <Badge status={c.status} />
                  </div>
                  <span className="text-[10px] font-mono text-slate-400">{c.phone}</span>
                  <div className="flex items-center justify-between text-[10px] text-slate-400 mt-1">
                    <span>{shortTs(c.last_activity)}</span>
                    <span className="bg-slate-50 px-1.5 py-0.5 rounded-full border border-slate-100">
                      {c.turn_count} msg{c.turn_count !== 1 ? 's' : ''}
                    </span>
                  </div>
                </div>
              )
            })}
          </div>
        </div>

        {/* RIGHT: thread */}
        <div className="flex-1 flex flex-col min-w-0 bg-[#f8fafc]">
          {!selectedId ? (
            <div className="flex flex-col items-center justify-center h-full text-slate-400 gap-4">
              <div className="w-16 h-16 rounded-2xl bg-white border border-slate-100 shadow-sm flex items-center justify-center">
                <MessageSquare className="w-7 h-7 text-slate-300" />
              </div>
              <div className="text-center">
                <p className="text-sm font-semibold text-slate-500">No conversation selected</p>
                <p className="text-xs mt-1">Pick one from the list to view the thread</p>
              </div>
            </div>
          ) : (
            <>
              {/* Thread header */}
              <div className="flex items-center justify-between px-6 py-3.5 border-b border-slate-100 bg-white shrink-0 shadow-sm">
                <div>
                  <p className="font-bold text-slate-800 text-sm">{seq?.name || '—'}</p>
                  <p className="text-xs font-mono text-slate-400 mt-0.5">{seq?.phone}</p>
                </div>
                <div className="flex items-center gap-3">
                  {seq && <Badge status={seq.status} />}
                  <span className="text-xs text-slate-400 font-mono bg-slate-50 px-2 py-0.5 rounded-lg border border-slate-100">#{seq?.id}</span>
                </div>
              </div>

              {/* Messages */}
              <div ref={scrollRef} className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
                {(thread?.timeline || []).map((msg: any, i: number) => {
                  const isCustomer = msg.side === 'customer'
                  return (
                    <div key={i} className={`flex ${isCustomer ? 'justify-start' : 'justify-end'}`}>
                      <div className="max-w-sm">
                        <div className={cn(
                          'text-sm px-4 py-2.5 shadow-sm leading-relaxed',
                          isCustomer
                            ? 'bg-white text-slate-800 border border-slate-100 rounded-2xl rounded-tl-sm'
                            : msg.channel === 'voice'
                              ? 'bg-gradient-to-br from-violet-500 to-purple-600 text-white rounded-2xl rounded-tr-sm'
                              : msg.label === 'Admin reply'
                                ? 'bg-gradient-to-br from-teal-500 to-emerald-600 text-white rounded-2xl rounded-tr-sm'
                                : 'bg-gradient-to-br from-[#6c63ff] to-[#a78bfa] text-white rounded-2xl rounded-tr-sm'
                        )}>
                          {msg.message}
                        </div>
                        <div className={`flex items-center gap-1.5 mt-1.5 text-[10px] text-slate-400 ${isCustomer ? '' : 'justify-end'}`}>
                          <span className={cn(
                            'px-2 py-0.5 rounded-full font-medium',
                            msg.channel === 'voice' ? 'bg-violet-100 text-violet-600' :
                            msg.label === 'Admin reply' ? 'bg-teal-100 text-teal-600' :
                            msg.label === 'AI reply' ? 'bg-indigo-100 text-indigo-600' :
                            'bg-slate-100 text-slate-500'
                          )}>{msg.label}</span>
                          {msg.status === 'failed' && (
                            <span className="text-rose-500 font-medium">✗ failed</span>
                          )}
                          <span>{shortTs(msg.ts)}</span>
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>

              {/* Reply box */}
              {seq?.status === 'handed_off' ? (
                <div className="shrink-0 border-t border-amber-100 bg-amber-50/70 px-6 py-4">
                  <div className="flex items-center gap-2 mb-3">
                    <span className="w-2 h-2 rounded-full bg-amber-400 animate-pulse" />
                    <span className="text-xs font-semibold text-amber-700">Handed off — you are the agent now</span>
                  </div>
                  <div className="flex gap-3 items-end">
                    <textarea
                      value={reply}
                      onChange={e => setReply(e.target.value)}
                      onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault()
                          if (reply.trim()) sendReply.mutate()
                        }
                      }}
                      rows={2}
                      placeholder="Type a reply…"
                      className="flex-1 border border-amber-200 rounded-xl px-4 py-2.5 text-sm resize-none focus:ring-2 focus:ring-amber-400/30 focus:border-amber-400 outline-none bg-white transition-all"
                    />
                    <button
                      onClick={() => reply.trim() && sendReply.mutate()}
                      disabled={sendReply.isPending || !reply.trim()}
                      className="bg-gradient-to-br from-amber-400 to-orange-500 hover:from-amber-500 hover:to-orange-600 disabled:opacity-40 text-white text-sm font-bold px-5 py-2.5 rounded-xl transition-all shrink-0 flex items-center gap-2 shadow-sm"
                    >
                      <Send className="w-3.5 h-3.5" /> Send
                    </button>
                  </div>
                  <p className="text-[10px] text-amber-600/70 mt-1.5">Enter to send · Shift+Enter for new line</p>
                </div>
              ) : (
                <div className="shrink-0 border-t border-slate-100 bg-white px-6 py-3 text-center text-xs text-slate-400">
                  {seq?.status === 'in_conversation' ? '🤖 AI agent is handling this conversation'
                    : seq?.status === 'active' ? '⏳ Awaiting customer reply — follow-up steps scheduled'
                    : seq?.status === 'suppressed' ? '✓ Sequence completed'
                    : seq?.status === 'opted_out' ? '🚫 Customer opted out — do not contact'
                    : 'Read only'}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
