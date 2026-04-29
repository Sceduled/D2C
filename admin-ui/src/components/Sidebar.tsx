import { NavLink } from 'react-router-dom'
import {
  LayoutDashboard, List, Users, MessageSquare,
  BarChart2, RefreshCw, LogOut, Zap,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import api from '@/lib/api'

const links = [
  { to: '/dashboard', label: 'Overview', icon: LayoutDashboard },
  { to: '/sequences', label: 'Sequences', icon: List },
  { to: '/conversations', label: 'Conversations', icon: MessageSquare },
  { to: '/crm', label: 'CRM', icon: BarChart2 },
  { to: '/customers', label: 'Customers', icon: Users },
  { to: '/queue', label: 'Retry Queue', icon: RefreshCw },
]

export default function Sidebar({ brandName }: { brandName: string }) {
  async function handleLogout() {
    await api.post('/logout')
    window.location.href = '/login'
  }

  return (
    <aside className="w-60 flex flex-col shrink-0 min-h-screen"
      style={{ background: 'linear-gradient(180deg, #0f0f23 0%, #1a1a3e 100%)' }}>

      {/* Logo */}
      <div className="px-5 py-5 border-b border-white/5">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-[#6c63ff] to-[#a78bfa] flex items-center justify-center shadow-lg shadow-purple-500/30">
            <Zap className="w-4 h-4 text-white" />
          </div>
          <div>
            <span className="text-sm font-bold text-white leading-none">{brandName}</span>
            <span className="block text-[10px] text-purple-300 font-medium tracking-widest uppercase mt-0.5">Admin</span>
          </div>
        </div>
      </div>

      {/* Nav */}
      <nav className="flex-1 px-3 py-4 space-y-0.5">
        {links.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            className={({ isActive }) =>
              cn(
                'flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-all duration-150',
                isActive
                  ? 'bg-gradient-to-r from-[#6c63ff]/20 to-[#a78bfa]/10 text-white border border-[#6c63ff]/30 shadow-sm'
                  : 'text-slate-400 hover:text-white hover:bg-white/5'
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon className={cn('w-4 h-4 shrink-0', isActive ? 'text-[#a78bfa]' : '')} />
                {label}
                {isActive && <span className="ml-auto w-1.5 h-1.5 rounded-full bg-[#6c63ff]" />}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      {/* Footer */}
      <div className="px-4 py-4 border-t border-white/5">
        <button
          onClick={handleLogout}
          className="flex items-center gap-2 text-xs text-slate-500 hover:text-white transition-colors w-full px-3 py-2 rounded-lg hover:bg-white/5"
        >
          <LogOut className="w-3.5 h-3.5" /> Sign out
        </button>
      </div>
    </aside>
  )
}
