"use client";

import {FormEvent, useState} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {BellRing, Plus, ShieldAlert} from "lucide-react";
import {api} from "@/lib/api";
import type {Watchlist} from "@/lib/types";
import {formatDate} from "@/lib/utils";
import {PageHeading} from "@/components/page-heading";

const emptyForm = {plate_pattern: "", category: "blacklist", label: "", severity: "high", notes: ""};

export default function IdentitiesPage() {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(emptyForm);
  const items = useQuery({queryKey: ["watchlists"], queryFn: () => api<Watchlist[]>("/api/v1/watchlists")});
  const create = useMutation({mutationFn: () => api<Watchlist>("/api/v1/watchlists", {method: "POST", body: JSON.stringify(form)}), onSuccess: () => {setForm(emptyForm); queryClient.invalidateQueries({queryKey: ["watchlists"]});}});
  function submit(event: FormEvent) {event.preventDefault(); create.mutate();}
  return <main className="page">
    <PageHeading eyebrow="Định danh đối tượng" title="Danh sách giám sát" subtitle="Whitelist, blacklist, VIP, xe truy nã, xe mất cắp và xe cấm" actions={<span className="status-pill"><BellRing size={13}/> Cảnh báo realtime</span>}/>
    <div className="split">
      <section className="panel"><div className="panel-header"><h2 className="panel-title">Hồ sơ biển số</h2><span className="tag">{items.data?.length ?? 0} hồ sơ</span></div><div className="table-wrap"><table><thead><tr><th>Biển số / mẫu</th><th>Nhóm</th><th>Định danh</th><th>Mức độ</th><th>Ngày tạo</th></tr></thead><tbody>{items.data?.map((item) => <tr key={item.id}><td><strong>{item.plate_pattern}</strong></td><td><span className="tag">{item.category}</span></td><td>{item.label}<br/><small>{item.notes}</small></td><td className={item.severity === "critical" ? "offline" : "unknown"}>{item.severity}</td><td>{formatDate(item.created_at)}</td></tr>)}</tbody></table></div>{!items.data?.length && <div className="empty">Chưa có hồ sơ định danh.</div>}</section>
      <aside className="panel"><div className="panel-header"><h2 className="panel-title">Đăng ký biển số</h2><Plus size={17} className="online"/></div><form style={{padding: 18}} onSubmit={submit}>
        <label className="field">Biển số hoặc mẫu (*, ?)<input className="input" value={form.plate_pattern} onChange={(event) => setForm({...form, plate_pattern: event.target.value})} placeholder="38A61447" required/></label>
        <label className="field">Nhóm<select className="select" value={form.category} onChange={(event) => setForm({...form, category: event.target.value})}><option value="whitelist">Whitelist</option><option value="blacklist">Blacklist</option><option value="vip">VIP</option><option value="wanted">Truy nã</option><option value="stolen">Xe mất cắp</option><option value="banned">Xe cấm</option></select></label>
        <label className="field">Định danh<input className="input" value={form.label} onChange={(event) => setForm({...form, label: event.target.value})} placeholder="Chủ xe / vụ việc" required/></label>
        <label className="field">Mức độ<select className="select" value={form.severity} onChange={(event) => setForm({...form, severity: event.target.value})}><option value="low">Thấp</option><option value="medium">Trung bình</option><option value="high">Cao</option><option value="critical">Khẩn cấp</option></select></label>
        <label className="field">Ghi chú<textarea className="input" rows={4} value={form.notes} onChange={(event) => setForm({...form, notes: event.target.value})}/></label>
        {create.error && <div className="error">{create.error.message}</div>}<button className="button primary" style={{width: "100%", justifyContent: "center"}} disabled={create.isPending}><ShieldAlert size={15}/> Đăng ký và kích hoạt</button>
      </form></aside>
    </div>
  </main>;
}
