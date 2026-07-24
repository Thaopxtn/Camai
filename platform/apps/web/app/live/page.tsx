"use client";

import {useQuery} from "@tanstack/react-query";
import {Expand, Grid2X2, RefreshCw, ScanLine} from "lucide-react";
import {api} from "@/lib/api";
import {useConsoleStore} from "@/lib/store";
import type {Camera, Overview} from "@/lib/types";
import {MetricCard} from "@/components/metric-card";
import {PageHeading} from "@/components/page-heading";

const grids = [1, 4, 9, 16, 25, 36, 64];

export default function LivePage() {
  const {grid, setGrid} = useConsoleStore();
  const cameras = useQuery({queryKey: ["cameras"], queryFn: () => api<Camera[]>("/api/v1/cameras"), refetchInterval: 15_000});
  const overview = useQuery({queryKey: ["overview"], queryFn: () => api<Overview>("/api/v1/overview"), refetchInterval: 10_000});
  const values = overview.data;
  const columns = Math.ceil(Math.sqrt(grid));
  return <main className="page">
    <PageHeading eyebrow="Trung tâm điều hành" title="Giám sát trực tiếp" subtitle="WebRTC độ trễ thấp · MSE/HLS tự động dự phòng · AI overlay theo camera" actions={<><button className="button"><RefreshCw size={15}/> Làm mới</button><button className="button"><Expand size={15}/> Toàn màn hình</button></>}/>
    <section className="metrics">
      <MetricCard label="Camera trực tuyến" value={`${values?.cameras_online ?? 0}/${values?.cameras_total ?? 0}`} detail="Trạng thái toàn hệ thống"/>
      <MetricCard label="Sự kiện hôm nay" value={values?.events_today ?? 0} detail="Người và phương tiện" tone="var(--blue)"/>
      <MetricCard label="Biển số hôm nay" value={values?.plates_today ?? 0} detail="Đã qua kiểm tra OCR" tone="var(--accent-2)"/>
      <MetricCard label="Cảnh báo" value={values?.watchlist_hits_today ?? 0} detail="Khớp danh sách giám sát" tone="var(--danger)"/>
      <MetricCard label="AI throughput" value={`${(values?.ai_fps ?? 0).toFixed(1)} FPS`} detail="Tổng các worker" tone="var(--warn)"/>
      <MetricCard label="Độ trễ live" value="WebRTC" detail="Ưu tiên thấp nhất" tone="var(--accent)"/>
    </section>
    <section className="panel">
      <div className="panel-header"><div><h2 className="panel-title">Tường camera</h2><span className="subtitle">Kéo thả, PTZ và ROI được bật theo năng lực thiết bị</span></div><div className="toolbar"><ScanLine size={16} className="online"/><Grid2X2 size={16}/>{grids.map((value) => <button key={value} className={`button ${grid === value ? "active" : ""}`} onClick={() => setGrid(value)}>{value}</button>)}</div></div>
      <div className="live-grid" style={{"--columns": columns} as React.CSSProperties}>
        {(cameras.data ?? []).slice(0, grid).map((camera) => <div className="camera-tile" key={camera.id}><iframe src={camera.live_url} title={camera.name} allow="autoplay; fullscreen"/><div className="camera-overlay"><div className="camera-label"><strong>{camera.name}</strong><span className={camera.status}>{camera.status.toUpperCase()}</span></div><div className="camera-meta"><span>CH {camera.channel}</span><span>{camera.location}</span><span>AI {camera.ai_enabled ? "ON" : "OFF"}</span><span>{camera.ai_fps.toFixed(1)} FPS</span></div></div></div>)}
        {!cameras.isLoading && !(cameras.data?.length) && <div className="empty" style={{gridColumn: "1/-1"}}><div><div style={{fontSize: 38, marginBottom: 8}}>◫</div><strong>Chưa có camera</strong><p>Thêm NVR hoặc camera ONVIF trong mục Hạ tầng.</p></div></div>}
      </div>
    </section>
  </main>;
}
