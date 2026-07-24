"use client";

import {useState, type FormEvent} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {Camera, Database, Plus, Radio, Radar, Server, X} from "lucide-react";
import {api} from "@/lib/api";
import type {Camera as CameraType, Nvr} from "@/lib/types";
import {PageHeading} from "@/components/page-heading";

type DiscoveredChannel = {channel: number; name: string};
type Discovery = {nvr_id: string; vendor: string; channels: DiscoveredChannel[]};
type NvrForm = {name: string; vendor: string; host: string; http_port: number; tcp_port: number; rtsp_port: number; username: string; password: string};

const initialForm: NvrForm = {name: "NVR cổng chính", vendor: "dahua", host: "", http_port: 8001, tcp_port: 37771, rtsp_port: 551, username: "admin", password: ""};

export default function InfrastructurePage() {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<NvrForm>(initialForm);
  const nvrs = useQuery({queryKey: ["nvrs"], queryFn: () => api<Nvr[]>("/api/v1/nvrs")});
  const cameras = useQuery({queryKey: ["cameras"], queryFn: () => api<CameraType[]>("/api/v1/cameras")});
  const createNvr = useMutation({
    mutationFn: () => api<Nvr>("/api/v1/nvrs", {method: "POST", body: JSON.stringify(form)}),
    onSuccess: async () => {await queryClient.invalidateQueries({queryKey: ["nvrs"]}); setShowForm(false);},
  });
  const discovery = useMutation({mutationFn: (id: string) => api<Discovery>(`/api/v1/nvrs/${id}/discover`, {method: "POST"})});
  const importCamera = useMutation({
    mutationFn: ({nvr, channel}: {nvr: Nvr; channel: DiscoveredChannel}) => api<CameraType>("/api/v1/cameras", {
      method: "POST",
      body: JSON.stringify({nvr_id: nvr.id, name: channel.name, location: nvr.name, channel: channel.channel, source_type: "nvr", stream_key: `nvr_${nvr.id.slice(0, 8)}_ch${channel.channel}`, ai_enabled: true}),
    }),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["cameras"]}),
  });

  function submit(event: FormEvent) {event.preventDefault(); createNvr.mutate();}
  const selectedNvr = nvrs.data?.find((item) => item.id === discovery.data?.nvr_id);

  return <main className="page">
    <PageHeading eyebrow="Hạ tầng video" title="NVR & Camera" subtitle="Dahua, Hikvision, KBVision, UNV, Vantech, Hanwha, Axis và ONVIF Generic" actions={<button className="button primary" onClick={() => setShowForm((value) => !value)}>{showForm ? <X size={15}/> : <Plus size={15}/>} {showForm ? "Đóng" : "Thêm thiết bị"}</button>}/>
    {showForm && <form className="panel device-form" onSubmit={submit}>
      <div className="panel-header"><h2 className="panel-title">Kết nối NVR mới</h2><span className="tag">Mật khẩu được mã hóa trước khi lưu</span></div>
      <div className="form-grid">
        <label className="field">Tên<input className="input" value={form.name} onChange={(e) => setForm({...form, name: e.target.value})} required/></label>
        <label className="field">Hãng<select className="select" value={form.vendor} onChange={(e) => setForm({...form, vendor: e.target.value})}><option value="dahua">Dahua</option><option value="hikvision">Hikvision</option><option value="kbvision">KBVision</option><option value="vantech">Vantech</option></select></label>
        <label className="field">Host / DDNS<input className="input" value={form.host} onChange={(e) => setForm({...form, host: e.target.value})} required/></label>
        <label className="field">HTTP<input className="input" type="number" value={form.http_port} onChange={(e) => setForm({...form, http_port: Number(e.target.value)})}/></label>
        <label className="field">TCP<input className="input" type="number" value={form.tcp_port} onChange={(e) => setForm({...form, tcp_port: Number(e.target.value)})}/></label>
        <label className="field">RTSP<input className="input" type="number" value={form.rtsp_port} onChange={(e) => setForm({...form, rtsp_port: Number(e.target.value)})}/></label>
        <label className="field">Tài khoản<input className="input" autoComplete="username" value={form.username} onChange={(e) => setForm({...form, username: e.target.value})} required/></label>
        <label className="field">Mật khẩu<input className="input" type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({...form, password: e.target.value})} required/></label>
      </div>
      {createNvr.isError && <p className="error">{createNvr.error.message}</p>}
      <div className="form-actions"><button className="button primary" disabled={createNvr.isPending}>{createNvr.isPending ? "Đang lưu…" : "Lưu và mã hóa"}</button></div>
    </form>}
    <section className="metrics"><Metric label="NVR" value={nvrs.data?.length ?? 0} icon={<Server/>}/><Metric label="Camera" value={cameras.data?.length ?? 0} icon={<Camera/>}/><Metric label="Trực tuyến" value={cameras.data?.filter((item) => item.status === "online").length ?? 0} icon={<Radio/>}/><Metric label="Nguồn RTSP" value={cameras.data?.filter((item) => item.source_type === "nvr").length ?? 0} icon={<Database/>}/></section>
    <div className="split"><section className="panel"><div className="panel-header"><h2 className="panel-title">Thiết bị ghi hình</h2><span className="tag">Thông tin đăng nhập được mã hóa</span></div><div className="table-wrap"><table><thead><tr><th>Tên</th><th>Hãng</th><th>Địa chỉ</th><th>Cổng</th><th>Kênh</th><th>Trạng thái</th><th/></tr></thead><tbody>{nvrs.data?.map((nvr) => <tr key={nvr.id}><td><strong>{nvr.name}</strong></td><td>{nvr.vendor}</td><td>{nvr.host}</td><td>HTTP {nvr.http_port}<br/>RTSP {nvr.rtsp_port}</td><td>{nvr.camera_count}</td><td className={nvr.status}>{nvr.status}</td><td><button className="button" onClick={() => discovery.mutate(nvr.id)} disabled={discovery.isPending}><Radar size={13}/> Dò kênh</button></td></tr>)}</tbody></table></div></section>
    <section className="panel"><div className="panel-header"><h2 className="panel-title">Camera đã cấp phép</h2><span className="tag">{cameras.data?.length ?? 0}</span></div><div className="table-wrap"><table><thead><tr><th>Camera</th><th>Kênh</th><th>AI</th><th>Trạng thái</th></tr></thead><tbody>{cameras.data?.map((camera) => <tr key={camera.id}><td><strong>{camera.name}</strong><br/><small>{camera.location}</small></td><td>{camera.channel}</td><td className={camera.ai_enabled ? "online" : "unknown"}>{camera.ai_enabled ? "Bật" : "Tắt"}</td><td className={camera.status}>{camera.status}</td></tr>)}</tbody></table></div></section></div>
    {(discovery.data || discovery.isError) && <section className="panel discovery-panel"><div className="panel-header"><h2 className="panel-title">Kênh tìm thấy trên {selectedNvr?.name ?? "NVR"}</h2><span className="tag">{discovery.data?.channels.length ?? 0} kênh</span></div>{discovery.isError ? <p className="error">{discovery.error.message}</p> : <div className="channel-grid">{discovery.data?.channels.map((channel) => {
      const imported = cameras.data?.some((camera) => camera.nvr_id === selectedNvr?.id && camera.channel === channel.channel);
      return <div className="channel-item" key={channel.channel}><div><strong>{channel.name}</strong><small>Kênh {channel.channel}</small></div><button className="button" disabled={!selectedNvr || importCamera.isPending || imported} onClick={() => selectedNvr && importCamera.mutate({nvr: selectedNvr, channel})}>{imported ? "Đã thêm" : <><Plus size={13}/> Thêm camera</>}</button></div>;
    })}</div>}</section>}
  </main>;
}

function Metric({label, value, icon}: {label: string; value: number; icon: React.ReactNode}) {return <div className="metric"><div style={{float: "right", color: "var(--accent)"}}>{icon}</div><div className="metric-label">{label}</div><div className="metric-value">{value}</div><small>Đồng bộ tự động</small></div>;}
