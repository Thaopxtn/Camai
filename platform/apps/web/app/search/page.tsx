"use client";

import {useState} from "react";
import {useQuery} from "@tanstack/react-query";
import {ImagePlus, Search, Waypoints} from "lucide-react";
import {api} from "@/lib/api";
import type {EventPage} from "@/lib/types";
import {formatDate} from "@/lib/utils";
import {PageHeading} from "@/components/page-heading";

export default function SearchPage() {
  const [plate, setPlate] = useState("");
  const [queryPlate, setQueryPlate] = useState("");
  const results = useQuery({queryKey: ["trace", queryPlate], queryFn: () => api<EventPage>(`/api/v1/events?plate=${encodeURIComponent(queryPlate)}&limit=100`), enabled: Boolean(queryPlate)});
  return <main className="page">
    <PageHeading eyebrow="Điều tra số" title="Truy tìm thông minh" subtitle="Theo biển số, thời gian, camera, thuộc tính xe và vector embedding" actions={<button className="button"><ImagePlus size={15}/> Tìm bằng ảnh</button>}/>
    <div className="split">
      <section className="panel"><div className="panel-header"><h2 className="panel-title">Dòng thời gian xuyên camera</h2><span className="tag">{results.data?.total ?? 0} lần xuất hiện</span></div>
        <div className="filters" style={{gridTemplateColumns: "1fr auto"}}><input className="input" value={plate} onChange={(event) => setPlate(event.target.value)} placeholder="Nhập đầy đủ hoặc một phần biển số"/><button className="button primary" onClick={() => setQueryPlate(plate)}><Search size={15}/> Truy tìm</button></div>
        <div className="table-wrap"><table><thead><tr><th>Thời gian</th><th>Biển số</th><th>Camera</th><th>Phương tiện</th><th>Hướng</th><th>Độ tin cậy</th></tr></thead><tbody>{results.data?.items.map((item) => <tr key={item.id}><td>{formatDate(item.occurred_at)}</td><td><strong>{item.plate_text}</strong></td><td>{item.camera_name}<br/><small>{item.camera_location}</small></td><td>{item.vehicle_type} · {item.vehicle_color}</td><td>{item.direction}</td><td className="online">{Math.round(item.ocr_score * 100)}%</td></tr>)}</tbody></table></div>
        {!results.data?.items.length && <div className="empty">Nhập biển số để dựng hành trình theo thời gian và vị trí camera.</div>}
      </section>
      <aside className="panel"><div className="panel-header"><h2 className="panel-title">Bản đồ hành trình</h2><Waypoints size={17} className="online"/></div><div className="event-image" style={{aspectRatio: "1/1.1", background: "linear-gradient(30deg, #0d1820, #102530)"}}><div style={{textAlign: "center"}}><Waypoints size={42}/><p>OpenLayers / Leaflet</p><small>Điểm camera sẽ xuất hiện khi có tọa độ</small></div></div></aside>
    </div>
  </main>;
}
