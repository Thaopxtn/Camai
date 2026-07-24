"use client";

import {useQuery} from "@tanstack/react-query";
import {Cpu, Gauge, ScanLine, SlidersHorizontal} from "lucide-react";
import {api} from "@/lib/api";
import type {AIModel} from "@/lib/types";
import {PageHeading} from "@/components/page-heading";

export default function SettingsPage() {
  const models = useQuery({queryKey: ["ai-models"], queryFn: () => api<AIModel[]>("/api/v1/ai-models")});
  return <main className="page"><PageHeading eyebrow="MLOps" title="Mô hình & cấu hình AI" subtitle="Chọn YOLO11, runtime, tracker, ngưỡng OCR/IoU và cấu hình theo camera" actions={<button className="button primary">Lưu cấu hình</button>}/>
    <div className="split"><section className="panel"><div className="panel-header"><h2 className="panel-title">Danh mục mô hình</h2><ScanLine size={17} className="online"/></div><div className="event-grid" style={{gridTemplateColumns: "repeat(2, minmax(0, 1fr))"}}>{models.data?.map((model) => <article className="event-card" key={model.id}><div className="event-body"><div className="event-main"><strong>{model.name}</strong><span className={`tag ${model.enabled ? "online" : ""}`}>{model.enabled ? "ACTIVE" : "STANDBY"}</span></div><div className="event-info"><span>{model.family} · {model.task}</span><span>{model.runtime} · {model.device}</span><span>Tracker: {String(model.config.tracker ?? "botsort")}</span></div></div></article>)}</div></section>
    <aside className="panel"><div className="panel-header"><h2 className="panel-title">Hiệu năng suy luận</h2><Cpu size={17} className="online"/></div><div style={{padding: 18}}><Setting label="Detection confidence" value="0.35" icon={<Gauge size={15}/>}/><Setting label="IoU threshold" value="0.50" icon={<SlidersHorizontal size={15}/>}/><Setting label="OCR threshold" value="0.62" icon={<ScanLine size={15}/>}/><label className="field">Tracker<select className="select" defaultValue="botsort"><option value="botsort">BoT-SORT</option><option value="bytetrack">ByteTrack</option><option value="deepsort">DeepSORT</option></select></label><label className="field">Runtime<select className="select" defaultValue="pytorch"><option>PyTorch / CUDA</option><option>TensorRT FP16</option><option>ONNX Runtime</option><option>OpenVINO</option></select></label><p className="subtitle">TensorRT/OpenVINO chỉ bật khi artifact đã được export và benchmark trên đúng phần cứng.</p></div></aside></div>
  </main>;
}

function Setting({label, value, icon}: {label: string; value: string; icon: React.ReactNode}) {return <label className="field">{label}<div style={{display: "flex", gap: 8, alignItems: "center"}}>{icon}<input className="input" defaultValue={value}/></div></label>;}
