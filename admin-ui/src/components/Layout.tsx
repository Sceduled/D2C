import { Outlet } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import Sidebar from './Sidebar'
import api from '@/lib/api'

export default function Layout() {
  const { data } = useQuery({
    queryKey: ['me'],
    queryFn: () => api.get('/me').then(r => r.data),
    retry: false,
  })

  return (
    <div className="flex h-screen bg-slate-50">
      <Sidebar brandName={data?.brand_name || 'D2C'} />
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        <Outlet />
      </div>
    </div>
  )
}
