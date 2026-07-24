"use client";

import Link from "next/link";
import {usePathname} from "next/navigation";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {BarChart3, Bell, Camera, CarFront, Database, LogOut, Menu, Moon, Search, Settings, ShieldCheck, Sun, Users} from "lucide-react";
import {api} from "@/lib/api";
import {useConsoleStore} from "@/lib/store";
import type {User} from "@/lib/types";
import {LoginScreen} from "./login-screen";

const links = [
  ["/live", "Giám sát trực tiếp", Camera], ["/events", "Sự kiện biển số", CarFront],
  ["/search", "Truy tìm thông minh", Search], ["/identities", "Định danh & cảnh báo", Users],
  ["/analytics", "Phân tích giao thông", BarChart3], ["/infrastructure", "NVR & Camera", Database],
  ["/settings", "Cấu hình AI", Settings],
] as const;

export function ConsoleShell({children}: {children: React.ReactNode}) {
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const {sidebarOpen, theme, toggleSidebar, toggleTheme} = useConsoleStore();
  const me = useQuery({queryKey: ["me"], queryFn: () => api<User>("/api/v1/auth/me"), retry: false});
  const logout = useMutation({mutationFn: () => api<void>("/api/v1/auth/logout", {method: "POST"}), onSettled: () => queryClient.setQueryData(["me"], null)});
  if (me.isLoading) return <div className="login-shell"><div className="skeleton" style={{width: 420, height: 380}}/></div>;
  if (!me.data) return <LoginScreen/>;
  return <div className={theme}>
    <div className={`console ${sidebarOpen ? "" : "collapsed"}`}>
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><ShieldCheck size={20}/></div><div className="brand-copy"><strong>CAMAI</strong><span>Command center</span></div></div>
        <nav className="nav">{links.map(([href, label, Icon]) => <Link key={href} href={href} className={pathname.startsWith(href) ? "active" : ""}><Icon size={18}/><span className="nav-label">{label}</span></Link>)}</nav>
      </aside>
      <div className="shell">
        <header className="topbar">
          <div className="topbar-left"><button className="icon-btn" onClick={toggleSidebar} aria-label="Thu gọn thanh bên"><Menu size={18}/></button><div className="status-pill"><span className="status-dot"/>Hệ thống trực tuyến</div></div>
          <div className="topbar-right"><button className="icon-btn" aria-label="Thông báo"><Bell size={17}/></button><button className="icon-btn" onClick={toggleTheme} aria-label="Đổi giao diện">{theme === "dark" ? <Sun size={17}/> : <Moon size={17}/>}</button><div className="user-chip"><div className="avatar">{me.data.display_name.slice(0, 1)}</div><span>{me.data.display_name}</span></div><button className="icon-btn" onClick={() => logout.mutate()} aria-label="Đăng xuất"><LogOut size={17}/></button></div>
        </header>
        {children}
      </div>
    </div>
  </div>;
}
