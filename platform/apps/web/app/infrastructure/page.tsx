"use client";

import {useState, useEffect, type FormEvent, useMemo} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {Camera, Database, Plus, Radio, Radar, Server, X, Trash2, Edit2, Settings, ChevronDown, ChevronUp} from "lucide-react";
import {api} from "@/lib/api";
import type {Camera as CameraType, Nvr} from "@/lib/types";
import {PageHeading} from "@/components/page-heading";

type DiscoveredChannel = {channel: number; name: string};
type Discovery = {nvr_id: string; vendor: string; channels: DiscoveredChannel[]};
type NvrForm = {name: string; vendor: string; host: string; http_port: number; tcp_port: number; rtsp_port: number; username: string; password: string};

const initialForm: NvrForm = {name: "NVR cổng chính", vendor: "dahua", host: "", http_port: 8001, tcp_port: 37771, rtsp_port: 554, username: "admin", password: ""};

export default function InfrastructurePage() {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [editingNvrId, setEditingNvrId] = useState<string | null>(null);
  const [form, setForm] = useState<NvrForm>(initialForm);
  const [quality, setQuality] = useState<"high" | "sub">("high");
  
  // Discovery Modal State
  const [showDiscovery, setShowDiscovery] = useState(false);
  const [selectedChannels, setSelectedChannels] = useState<number[]>([]);
  const [expandedNvrs, setExpandedNvrs] = useState<Record<string, boolean>>({});
  const [sortConfig, setSortConfig] = useState<{key: keyof CameraType, direction: 'asc'|'desc'} | null>(null);

  const requestSort = (key: keyof CameraType) => {
    let direction: 'asc' | 'desc' = 'asc';
    if (sortConfig && sortConfig.key === key && sortConfig.direction === 'asc') direction = 'desc';
    setSortConfig({key, direction});
  };

  const sortCameras = (camList: CameraType[]) => {
    if (!sortConfig) return camList;
    return [...camList].sort((a, b) => {
      const aVal = a[sortConfig.key] || "";
      const bVal = b[sortConfig.key] || "";
      if (aVal < bVal) return sortConfig.direction === 'asc' ? -1 : 1;
      if (aVal > bVal) return sortConfig.direction === 'asc' ? 1 : -1;
      return 0;
    });
  };


  const nvrs = useQuery({queryKey: ["nvrs"], queryFn: () => api<Nvr[]>("/api/v1/nvrs")});
  const cameras = useQuery({queryKey: ["cameras"], queryFn: () => api<CameraType[]>("/api/v1/cameras")});

  const createNvr = useMutation({
    mutationFn: () => api<Nvr>("/api/v1/nvrs", {method: "POST", body: JSON.stringify(form)}),
    onSuccess: async () => {await queryClient.invalidateQueries({queryKey: ["nvrs"]}); handleCancelForm();},
  });
  const updateNvr = useMutation({
    mutationFn: () => api<Nvr>(`/api/v1/nvrs/${editingNvrId}`, {method: "PUT", body: JSON.stringify(form)}),
    onSuccess: async () => {await queryClient.invalidateQueries({queryKey: ["nvrs"]}); handleCancelForm();},
  });
  const deleteNvr = useMutation({
    mutationFn: (id: string) => api(`/api/v1/nvrs/${id}`, {method: "DELETE"}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["nvrs", "cameras"]}),
  });
  const deleteCamera = useMutation({
    mutationFn: (id: string) => api(`/api/v1/cameras/${id}`, {method: "DELETE"}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["cameras"]}),
  });
  const discovery = useMutation({
    mutationFn: (id: string) => api<Discovery>(`/api/v1/nvrs/${id}/discover`, {method: "POST"}),
    onSuccess: () => {
      setSelectedChannels([]);
      setShowDiscovery(true);
    }
  });
  
  const importAllCameras = useMutation({
    mutationFn: async ({nvr, channels}: {nvr: Nvr; channels: DiscoveredChannel[]}) => {
      const promises = channels.map(channel => api<CameraType>("/api/v1/cameras", {
        method: "POST",
        body: JSON.stringify({nvr_id: nvr.id, name: channel.name, location: nvr.name, channel: channel.channel, source_type: "nvr", stream_key: `nvr_${nvr.id.slice(0, 8)}_ch${channel.channel}`, ai_enabled: true, quality}),
      }));
      return Promise.all(promises);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({queryKey: ["cameras"]});
      setShowDiscovery(false);
    },
  });
  
  
  const probeCameras = useMutation({
    mutationFn: (id: string) => api<{ [key: string]: string }>(`/api/v1/nvrs/${id}/probe-cameras`, {method: "POST"}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["cameras"]}),
  });
  const probeNvr = useMutation({
    mutationFn: (id: string) => api<{id: string, status: string}>(`/api/v1/nvrs/${id}/probe`, {method: "POST"}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["nvrs"]}),
  });

  useEffect(() => {
    if (nvrs.data) {
      const unknowns = nvrs.data.filter(n => n.status === "unknown");
      unknowns.forEach(nvr => probeNvr.mutate(nvr.id));
    }
  }, [nvrs.data]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const interval = setInterval(() => {
      Object.entries(expandedNvrs).forEach(([id, expanded]) => {
        if (expanded) probeCameras.mutate(id);
      });
    }, 15000);
    return () => clearInterval(interval);
  }, [expandedNvrs]); // eslint-disable-line react-hooks/exhaustive-deps


  function submit(event: FormEvent) {
    event.preventDefault(); 
    if (editingNvrId) updateNvr.mutate();
    else createNvr.mutate();
  }

  function handleEditNvr(nvr: Nvr) {
    setEditingNvrId(nvr.id);
    setForm({name: nvr.name, vendor: nvr.vendor, host: nvr.host, http_port: nvr.http_port, tcp_port: nvr.tcp_port, rtsp_port: nvr.rtsp_port, username: "", password: ""});
    setShowForm(true);
  }

  function handleCancelForm() {
    setShowForm(false);
    setEditingNvrId(null);
    setForm(initialForm);
  }

  const selectedNvr = nvrs.data?.find((item) => item.id === discovery.data?.nvr_id);
  const unimportedChannels = useMemo(() => {
    return discovery.data?.channels.filter(ch => !cameras.data?.some(cam => cam.nvr_id === selectedNvr?.id && cam.channel === ch.channel)) || [];
  }, [discovery.data, cameras.data, selectedNvr]);

  const allSelected = unimportedChannels.length > 0 && selectedChannels.length === unimportedChannels.length;
  const toggleSelectAll = () => {
    if (allSelected) setSelectedChannels([]);
    else setSelectedChannels(unimportedChannels.map(ch => ch.channel));
  };

  const handleImportSelected = () => {
    if (!selectedNvr || selectedChannels.length === 0) return;
    const channelsToImport = unimportedChannels.filter(ch => selectedChannels.includes(ch.channel));
    importAllCameras.mutate({nvr: selectedNvr, channels: channelsToImport});
  };

  const standaloneCameras = sortCameras(cameras.data?.filter(c => !c.nvr_id) || []);

  return <main className="page">
    <PageHeading eyebrow="Hạ tầng video" title="NVR & Camera" subtitle="Quản lý và Dò tìm Thiết bị (Dahua, Hikvision, KBVision...)" actions={<button className="button primary" onClick={() => setShowForm(true)}><Plus size={15}/> Thêm NVR</button>}/>
    
    <section className="metrics"><Metric label="NVR" value={nvrs.data?.length ?? 0} icon={<Server/>}/><Metric label="Camera" value={cameras.data?.length ?? 0} icon={<Camera/>}/><Metric label="Trực tuyến" value={cameras.data?.filter((item) => item.status === "online").length ?? 0} icon={<Radio/>}/><Metric label="Nguồn RTSP" value={cameras.data?.filter((item) => item.source_type === "nvr").length ?? 0} icon={<Database/>}/></section>
    
    <div className="nvr-list">
      {nvrs.data?.map(nvr => {
        const nvrCameras = sortCameras(cameras.data?.filter(c => c.nvr_id === nvr.id) || []);
        const isExpanded = expandedNvrs[nvr.id];
        
        const toggleExpanded = () => {
          const willExpand = !isExpanded;
          setExpandedNvrs(prev => ({...prev, [nvr.id]: willExpand}));
          
          if (willExpand && nvrCameras.some(c => c.status === "unknown" || !c.status)) {
            probeCameras.mutate(nvr.id);
          }
        };

        return (
          <section className="nvr-card" key={nvr.id}>
            <div className="nvr-card-header" style={{cursor: "pointer"}} onClick={toggleExpanded}>
              <div>
                <h3 style={{margin: 0, fontSize: "16px", display: "flex", alignItems: "center", gap: "8px"}}>
                  <Server size={18} color="var(--accent)"/> {nvr.name}
                  {isExpanded ? <ChevronUp size={16} color="var(--muted)"/> : <ChevronDown size={16} color="var(--muted)"/>}
                </h3>
                <div style={{color: "var(--muted)", fontSize: "12px", marginTop: "4px"}}>
                  {nvr.vendor} • {nvr.host} • HTTP {nvr.http_port} • RTSP {nvr.rtsp_port}
                  <span className={`tag ${nvr.status}`} style={{marginLeft: "8px"}}>
                    {nvr.status === "online" ? "Trực tuyến" : nvr.status === "offline" ? "Mất kết nối" : "Đang kiểm tra..."}
                  </span>
                </div>
              </div>
              <div className="toolbar" onClick={(e) => e.stopPropagation()}>
                <button className="button" onClick={() => probeNvr.mutate(nvr.id)} disabled={probeNvr.isPending}>Kiểm tra NVR</button>
                <button className="button" onClick={() => discovery.mutate(nvr.id)} disabled={discovery.isPending}>
                  {discovery.isPending && discovery.variables === nvr.id ? "Đang dò..." : <><Radar size={13}/> Dò kênh</>}
                </button>
                <button className="button" onClick={() => handleEditNvr(nvr)}><Edit2 size={13}/></button>
                <button className="button" onClick={() => {if (confirm(`Xóa NVR ${nvr.name} và toàn bộ ${nvrCameras.length} camera bên trong?`)) deleteNvr.mutate(nvr.id)}}>
                  <Trash2 size={13} color="red"/>
                </button>
              </div>
            </div>
            
            {isExpanded && (
              nvrCameras.length > 0 ? (
                <div className="nvr-card-body">
                  {(probeCameras.isPending && probeCameras.variables === nvr.id) && (
                    <div style={{padding: "10px 15px", fontSize: "12px", color: "var(--accent)", background: "rgb(64 224 182 / 8%)", borderBottom: "1px solid var(--line)"}}>
                      Đang lấy thông tin trạng thái camera từ NVR...
                    </div>
                  )}
                  <table>
                    <thead>
                      <tr><th style={{cursor:"pointer"}} onClick={() => requestSort('name')}>Camera {sortConfig?.key==='name'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{cursor:"pointer"}} onClick={() => requestSort('channel')}>Kênh {sortConfig?.key==='channel'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{cursor:"pointer"}} onClick={() => requestSort('ai_enabled')}>AI {sortConfig?.key==='ai_enabled'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{cursor:"pointer"}} onClick={() => requestSort('status')}>Trạng thái {sortConfig?.key==='status'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{textAlign:"right"}}>Thao tác</th></tr>
                    </thead>
                    <tbody>
                      {nvrCameras.map((camera) => (
                        <tr key={camera.id}>
                          <td><strong>{camera.name}</strong><br/><small>{camera.stream_key}</small></td>
                          <td>{camera.channel}</td>
                          <td className={camera.ai_enabled ? "online" : "unknown"}>{camera.ai_enabled ? "Bật" : "Tắt"}</td>
                          <td className={camera.status}>{camera.status}</td>
                          <td style={{textAlign:"right"}}><button className="button" style={{padding:"6px 10px", minHeight:0}} onClick={() => {if (confirm("Xóa camera này?")) deleteCamera.mutate(camera.id)}}><Trash2 size={14} color="var(--muted)"/></button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty" style={{minHeight: "80px", padding: "15px"}}>NVR chưa có camera nào được thêm. Hãy bấm "Dò kênh".</div>
              )
            )}
          </section>
        )
      })}
      
      {standaloneCameras.length > 0 && (
        <section className="nvr-card">
          <div className="nvr-card-header">
            <h3 style={{margin: 0, fontSize: "16px", display: "flex", alignItems: "center", gap: "8px"}}><Camera size={18}/> Camera Khác (Độc lập)</h3>
          </div>
          <div className="nvr-card-body">
            <table>
              <thead>
                <tr><th style={{cursor:"pointer"}} onClick={() => requestSort('name')}>Camera {sortConfig?.key==='name'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{cursor:"pointer"}} onClick={() => requestSort('channel')}>Kênh {sortConfig?.key==='channel'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th>Nguồn</th><th style={{cursor:"pointer"}} onClick={() => requestSort('ai_enabled')}>AI {sortConfig?.key==='ai_enabled'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{cursor:"pointer"}} onClick={() => requestSort('status')}>Trạng thái {sortConfig?.key==='status'?(sortConfig.direction==='asc'?'↑':'↓'):''}</th><th style={{textAlign:"right"}}>Thao tác</th></tr>
              </thead>
              <tbody>
                {standaloneCameras.map((camera) => (
                  <tr key={camera.id}>
                    <td><strong>{camera.name}</strong><br/><small>{camera.stream_key}</small></td>
                    <td>{camera.channel}</td>
                    <td>{camera.source_type}</td>
                    <td className={camera.ai_enabled ? "online" : "unknown"}>{camera.ai_enabled ? "Bật" : "Tắt"}</td>
                    <td className={camera.status}>{camera.status}</td>
                    <td style={{textAlign:"right"}}><button className="button" style={{padding:"6px 10px", minHeight:0}} onClick={() => {if (confirm("Xóa camera này?")) deleteCamera.mutate(camera.id)}}><Trash2 size={14} color="var(--muted)"/></button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>

    {/* NVR Form Modal */}
    {showForm && (
      <div className="modal-overlay">
        <div className="modal-content">
          <div className="modal-header">
            <h2 style={{margin:0, fontSize:"18px"}}>{editingNvrId ? "Cập nhật NVR" : "Kết nối NVR mới"}</h2>
            <button className="icon-btn" style={{border:"none"}} onClick={handleCancelForm}><X size={20}/></button>
          </div>
          <form onSubmit={submit}>
            <div className="modal-body">
              <div className="form-grid">
                <label className="field">Tên NVR<input className="input" value={form.name} onChange={(e) => setForm({...form, name: e.target.value})} required/></label>
                <label className="field">Hãng<select className="select" value={form.vendor} onChange={(e) => setForm({...form, vendor: e.target.value})}><option value="dahua">Dahua</option><option value="hikvision">Hikvision</option><option value="kbvision">KBVision</option><option value="vantech">Vantech</option><option value="onvif">ONVIF</option></select></label>
                <label className="field">Host / IP / DDNS<input className="input" value={form.host} onChange={(e) => setForm({...form, host: e.target.value})} required/></label>
                <label className="field">HTTP Port<input className="input" type="number" value={form.http_port} onChange={(e) => setForm({...form, http_port: Number(e.target.value)})}/></label>
                <label className="field">TCP Port<input className="input" type="number" value={form.tcp_port} onChange={(e) => setForm({...form, tcp_port: Number(e.target.value)})}/></label>
                <label className="field">RTSP Port<input className="input" type="number" value={form.rtsp_port} onChange={(e) => setForm({...form, rtsp_port: Number(e.target.value)})}/></label>
                <label className="field">Tài khoản<input className="input" autoComplete="username" value={form.username} onChange={(e) => setForm({...form, username: e.target.value})} required/></label>
                <label className="field">Mật khẩu mới (bỏ trống nếu giữ cũ)<input className="input" type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({...form, password: e.target.value})} required={!editingNvrId}/></label>
              </div>
              {createNvr.isError && <p className="error" style={{marginTop:"15px"}}>{createNvr.error.message}</p>}
              {updateNvr.isError && <p className="error" style={{marginTop:"15px"}}>{updateNvr.error.message}</p>}
            </div>
            <div className="modal-footer">
              <button type="button" className="button" onClick={handleCancelForm}>Hủy</button>
              <button type="submit" className="button primary" disabled={createNvr.isPending || updateNvr.isPending}>
                {(createNvr.isPending || updateNvr.isPending) ? "Đang lưu…" : "Lưu và mã hóa"}
              </button>
            </div>
          </form>
        </div>
      </div>
    )}

    {/* Discovery Modal */}
    {showDiscovery && selectedNvr && (
      <div className="modal-overlay">
        <div className="modal-content large">
          <div className="modal-header">
            <h2 style={{margin:0, fontSize:"18px"}}>Kênh tìm thấy trên {selectedNvr.name}</h2>
            <button className="icon-btn" style={{border:"none"}} onClick={() => setShowDiscovery(false)}><X size={20}/></button>
          </div>
          <div className="modal-body">
            {discovery.isError ? (
              <p className="error">{discovery.error.message}</p>
            ) : unimportedChannels.length === 0 ? (
              <div className="empty">Tất cả kênh hiện tại đều đã được thêm vào hệ thống.</div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th style={{width:"40px", textAlign:"center"}}>
                        <input type="checkbox" className="checkbox" checked={allSelected} onChange={toggleSelectAll} />
                      </th>
                      <th>Kênh</th>
                      <th>Tên trên NVR</th>
                      <th>Luồng kết nối</th>
                    </tr>
                  </thead>
                  <tbody>
                    {unimportedChannels.map(ch => (
                      <tr key={ch.channel}>
                        <td style={{textAlign:"center"}}>
                          <input type="checkbox" className="checkbox" checked={selectedChannels.includes(ch.channel)} onChange={() => {
                            if (selectedChannels.includes(ch.channel)) setSelectedChannels(selectedChannels.filter(id => id !== ch.channel));
                            else setSelectedChannels([...selectedChannels, ch.channel]);
                          }} />
                        </td>
                        <td>Kênh {ch.channel}</td>
                        <td><strong>{ch.name}</strong></td>
                        <td>rtsp://{selectedNvr.host}:{selectedNvr.rtsp_port}/...</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          {unimportedChannels.length > 0 && (
            <div className="modal-footer" style={{alignItems:"center", justifyContent:"space-between"}}>
              <div style={{display:"flex", alignItems:"center", gap:"10px"}}>
                <span className="tag">{selectedChannels.length} đang chọn</span>
              </div>
              <div style={{display:"flex", gap:"10px"}}>
                <button className="button" onClick={() => setShowDiscovery(false)}>Hủy</button>
                <button className="button primary" disabled={selectedChannels.length === 0 || importAllCameras.isPending} onClick={handleImportSelected}>
                  {importAllCameras.isPending ? "Đang thêm..." : `Thêm ${selectedChannels.length} camera`}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    )}
  </main>;
}

function Metric({label, value, icon}: {label: string; value: number; icon: React.ReactNode}) {return <div className="metric"><div style={{float: "right", color: "var(--accent)"}}>{icon}</div><div className="metric-label">{label}</div><div className="metric-value">{value}</div><small>Đồng bộ tự động</small></div>;}
