"use client";

import {useState, useEffect} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {Camera as CameraIcon, Cpu, Gauge, ScanLine, SlidersHorizontal, Video, Check} from "lucide-react";
import {api} from "@/lib/api";
import type {AIModel, Camera} from "@/lib/types";
import {PageHeading} from "@/components/page-heading";

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const models = useQuery({queryKey: ["ai-models"], queryFn: () => api<AIModel[]>("/api/v1/ai-models")});
  const cameras = useQuery({queryKey: ["cameras"], queryFn: () => api<Camera[]>("/api/v1/cameras")});
  
  const aiConfigQuery = useQuery({queryKey: ["ai-config"], queryFn: () => api<any>("/api/v1/settings/ai")});
  const [config, setConfig] = useState({confidence: 0.35, iou: 0.50, ocr_threshold: 0.62, tracker: "botsort", runtime: "pytorch", device: "cpu"});
  
  useEffect(() => {
    if (aiConfigQuery.data) {
      setConfig(prev => ({...prev, ...aiConfigQuery.data}));
    }
  }, [aiConfigQuery.data]);

  const updateConfig = useMutation({
    mutationFn: (payload: any) => api("/api/v1/settings/ai", {method: "PUT", body: JSON.stringify(payload)}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["ai-config"]}),
  });

  const updateCamera = useMutation({
    mutationFn: ({id, payload}: {id: string, payload: {ai_enabled?: boolean, quality?: string}}) => 
      api<Camera>(`/api/v1/cameras/${id}`, {method: "PUT", body: JSON.stringify(payload)}),
    onSuccess: () => queryClient.invalidateQueries({queryKey: ["cameras"]}),
  });

  return <main className="page">
    <PageHeading eyebrow="MLOps" title="Mô hình & cấu hình AI" subtitle="Chọn YOLO11, runtime, tracker, ngưỡng OCR/IoU và cấu hình theo camera" actions={<button className="button primary" onClick={() => updateConfig.mutate(config)} disabled={updateConfig.isPending}>{updateConfig.isPending ? "Đang lưu..." : "Lưu cấu hình"}</button>}/>
    <div className="split">
      <div style={{display: "flex", flexDirection: "column", gap: 20}}>
        <section className="panel">
          <div className="panel-header"><h2 className="panel-title">Danh mục mô hình</h2><ScanLine size={17} className="online"/></div>
          <div className="event-grid" style={{gridTemplateColumns: "repeat(2, minmax(0, 1fr))"}}>
            {models.data?.map((model) => <article className="event-card" key={model.id}>
              <div className="event-body">
                <div className="event-main"><strong>{model.name}</strong><span className={`tag ${model.enabled ? "online" : ""}`}>{model.enabled ? "ACTIVE" : "STANDBY"}</span></div>
                <div className="event-info"><span>{model.family} · {model.task}</span><span>{model.runtime} · {model.device}</span><span>Tracker: {String(model.config.tracker ?? "botsort")}</span></div>
              </div>
            </article>)}
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">Cấu hình theo Camera</h2>
              <span className="subtitle">Bật tắt luồng phân tích AI và cấu hình độ phân giải cho từng camera.</span>
            </div>
            <Video size={17} className="online"/>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Tên Camera</th>
                  <th>Phân tích AI</th>
                  <th>Chất lượng luồng</th>
                </tr>
              </thead>
              <tbody>
                {cameras.data?.map(cam => (
                  <tr key={cam.id}>
                    <td>
                      <div style={{display: "flex", alignItems: "center", gap: 8}}>
                        <CameraIcon size={14} color="var(--muted)"/>
                        <strong>{cam.name}</strong>
                      </div>
                      <small style={{color: "var(--muted)", marginLeft: 22}}>{cam.location || cam.stream_key}</small>
                    </td>
                    <td>
                      <label style={{display: "flex", alignItems: "center", gap: 8, cursor: "pointer"}}>
                        <input type="checkbox" className="checkbox" checked={cam.ai_enabled} 
                          onChange={(e) => updateCamera.mutate({id: cam.id, payload: {ai_enabled: e.target.checked}})} 
                          disabled={updateCamera.isPending && updateCamera.variables?.id === cam.id} />
                        <span className={cam.ai_enabled ? "online" : "unknown"}>{cam.ai_enabled ? "Đang bật" : "Đã tắt"}</span>
                      </label>
                    </td>
                    <td>
                      <select className="select" value={cam.quality || "high"} 
                        onChange={(e) => updateCamera.mutate({id: cam.id, payload: {quality: e.target.value}})}
                        disabled={updateCamera.isPending && updateCamera.variables?.id === cam.id}
                        style={{minWidth: 150}}>
                        <option value="high">Luồng chính (AI)</option>
                        <option value="sub">Luồng phụ (Nhẹ)</option>
                      </select>
                    </td>
                  </tr>
                ))}
                {(!cameras.data || cameras.data.length === 0) && (
                  <tr><td colSpan={3} style={{textAlign: "center", padding: 20, color: "var(--muted)"}}>Chưa có camera nào được cấu hình</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
      
      <aside className="panel" style={{alignSelf: "flex-start", position: "sticky", top: 20}}>
        <div className="panel-header"><h2 className="panel-title">Hiệu năng suy luận</h2><Cpu size={17} className="online"/></div>
        <div style={{padding: 18}}>
          <label className="field">Detection confidence
            <div style={{display: "flex", gap: 8, alignItems: "center"}}><Gauge size={15}/>
              <input className="input" type="number" step="0.05" value={config.confidence} onChange={e => setConfig({...config, confidence: parseFloat(e.target.value)})} />
            </div>
          </label>
          <label className="field">IoU threshold
            <div style={{display: "flex", gap: 8, alignItems: "center"}}><SlidersHorizontal size={15}/>
              <input className="input" type="number" step="0.05" value={config.iou} onChange={e => setConfig({...config, iou: parseFloat(e.target.value)})} />
            </div>
          </label>
          <label className="field">OCR threshold
            <div style={{display: "flex", gap: 8, alignItems: "center"}}><ScanLine size={15}/>
              <input className="input" type="number" step="0.01" value={config.ocr_threshold} onChange={e => setConfig({...config, ocr_threshold: parseFloat(e.target.value)})} />
            </div>
          </label>
          <label className="field">Tracker
            <select className="select" value={config.tracker} onChange={e => setConfig({...config, tracker: e.target.value})}>
              <option value="botsort">BoT-SORT</option>
              <option value="bytetrack">ByteTrack</option>
              <option value="deepsort">DeepSORT</option>
            </select>
          </label>
          <label className="field">Runtime
            <select className="select" value={config.runtime} onChange={e => setConfig({...config, runtime: e.target.value})}>
              <option value="pytorch">PyTorch / CUDA</option>
              <option value="tensorrt">TensorRT FP16</option>
              <option value="onnx">ONNX Runtime</option>
              <option value="openvino">OpenVINO</option>
            </select>
          </label>
          <p className="subtitle">TensorRT/OpenVINO chỉ bật khi artifact đã được export và benchmark trên đúng phần cứng.</p>
        </div>
      </aside>
    </div>
  </main>;
}

