"use client";

import {FormEvent, useState, useEffect} from "react";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {Download, Filter, Search} from "lucide-react";
import {api} from "@/lib/api";
import type {Camera, EventPage} from "@/lib/types";
import {EventCard} from "@/components/event-card";
import {PageHeading} from "@/components/page-heading";

export default function EventsPage() {
  const [draft, setDraft] = useState({plate: "", camera: "", type: "", color: ""});
  const [filters, setFilters] = useState(draft);
  const cameras = useQuery({queryKey: ["cameras"], queryFn: () => api<Camera[]>("/api/v1/cameras")});
  const query = new URLSearchParams();
  if (filters.plate) query.set("plate", filters.plate);
  if (filters.camera) query.set("camera_id", filters.camera);
  if (filters.type) query.set("vehicle_type", filters.type);
  if (filters.color) query.set("vehicle_color", filters.color);
  const queryClient = useQueryClient();
    useEffect(() => {
    const wsUrl = process.env.NODE_ENV === "production" ? `wss://${window.location.host}/api/v1/ws/events` : `ws://127.0.0.1:8000/api/v1/ws/events`;
    const ws = new WebSocket(wsUrl);
    ws.onmessage = (msg) => {
      try {
        const data = JSON.parse(msg.data);
        if (data.type === "event.created") {
          // Ideally update the react-query cache
          queryClient.setQueryData(["events", filters], (old: any) => {
            if (!old) return old;
            return {
              ...old,
              items: [data.data, ...old.items],
              total: old.total + 1
            };
          });
        }
      } catch (e) {}
    };
    return () => ws.close();
  }, [filters]);
  const events = useQuery({queryKey: ["events", filters], queryFn: () => api<EventPage>(`/api/v1/events?${query}`), refetchInterval: false});
  function submit(event: FormEvent) {event.preventDefault(); setFilters({...draft});}
  return <main className="page">
    <PageHeading eyebrow="ANPR / LPR" title="Sự kiện biển số" subtitle="Thẻ sự kiện metadata-only với ảnh xe, ảnh biển số và đường dẫn playback NVR" actions={<button className="button"><Download size={15}/> Xuất dữ liệu</button>}/>
    <section className="panel">
      <form className="filters" onSubmit={submit}>
        <input className="input" value={draft.plate} onChange={(event) => setDraft({...draft, plate: event.target.value})} placeholder="Nhập biển số, ví dụ 38A61447"/>
        <select className="select" value={draft.camera} onChange={(event) => setDraft({...draft, camera: event.target.value})}><option value="">Tất cả camera</option>{cameras.data?.map((camera) => <option value={camera.id} key={camera.id}>{camera.name}</option>)}</select>
        <select className="select" value={draft.type} onChange={(event) => setDraft({...draft, type: event.target.value})}><option value="">Mọi phương tiện</option><option value="motorbike">Xe máy</option><option value="car">Ô tô</option><option value="bus">Xe buýt</option><option value="truck">Xe tải</option></select>
        <select className="select" value={draft.color} onChange={(event) => setDraft({...draft, color: event.target.value})}><option value="">Mọi màu xe</option><option value="white">Trắng</option><option value="black">Đen</option><option value="red">Đỏ</option><option value="blue">Xanh</option></select>
        <button className="button primary" type="submit"><Search size={15}/> Tìm kiếm</button>
      </form>
      <div className="panel-header"><span className="subtitle"><Filter size={13} style={{display: "inline", marginRight: 6}}/>{events.data?.total ?? 0} kết quả</span><span className="status-pill"><span className="status-dot"/>Realtime</span></div>
      {events.data?.items.length ? <div className="event-grid">{events.data.items.map((event) => <EventCard event={event} key={event.id}/>)}</div> : <div className="empty">Chưa có sự kiện phù hợp. Worker AI chỉ ghi biển số đã vượt ngưỡng OCR và bộ kiểm tra định dạng.</div>}
    </section>
  </main>;
}
