"use client";

import {FormEvent, useState} from "react";
import {useMutation, useQueryClient} from "@tanstack/react-query";
import {ShieldCheck} from "lucide-react";
import {api} from "@/lib/api";

export function LoginScreen() {
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("admin@camai.vn");
  const [password, setPassword] = useState("");
  const mutation = useMutation({
    mutationFn: () => api("/api/v1/auth/login", {method: "POST", body: JSON.stringify({email, password})}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["me"]}),
  });
  function submit(event: FormEvent) {event.preventDefault(); mutation.mutate();}
  return <main className="login-shell">
    <form className="login-card" onSubmit={submit}>
      <div className="brand"><div className="brand-mark"><ShieldCheck size={20}/></div><div className="brand-copy"><strong>CAMAI</strong><span>Command center</span></div></div>
      <div className="eyebrow">Truy cập bảo mật</div>
      <h1>Đăng nhập hệ thống</h1>
      <p className="subtitle">Phiên làm việc dùng cookie HttpOnly, CSRF và phân quyền RBAC.</p>
      <label className="field">Email<input className="input" type="email" autoComplete="username" value={email} onChange={(event) => setEmail(event.target.value)} required/></label>
      <label className="field">Mật khẩu<input className="input" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} minLength={8} required/></label>
      {mutation.error && <div className="error">{mutation.error.message}</div>}
      <button className="button primary" style={{width: "100%", justifyContent: "center", marginTop: 16}} disabled={mutation.isPending}>{mutation.isPending ? "Đang xác thực…" : "Đăng nhập"}</button>
    </form>
  </main>;
}
