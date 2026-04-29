import type { ComponentType } from 'react'

interface Props {
  label: string
  value: string | number
  icon: ComponentType<{ className?: string }>
  gradient: string
  iconBg: string
  change?: string
}

export default function StatCard({ label, value, icon: Icon, gradient, iconBg, change }: Props) {
  return (
    <div className={`relative overflow-hidden rounded-2xl p-5 text-white ${gradient} shadow-lg`}>
      {/* Background decoration */}
      <div className="absolute -top-4 -right-4 w-24 h-24 rounded-full bg-white/5" />
      <div className="absolute -bottom-6 -right-6 w-32 h-32 rounded-full bg-white/5" />

      <div className="relative flex items-start justify-between">
        <div>
          <p className="text-xs font-medium text-white/60 uppercase tracking-widest mb-2">{label}</p>
          <p className="text-3xl font-bold text-white">{value}</p>
          {change && <p className="text-xs text-white/50 mt-1">{change}</p>}
        </div>
        <div className={`w-10 h-10 rounded-xl ${iconBg} flex items-center justify-center shadow-inner`}>
          <Icon className="w-5 h-5 text-white" />
        </div>
      </div>
    </div>
  )
}
