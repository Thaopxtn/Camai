"use client";

import {useEffect, useRef} from "react";
import {useQuery} from "@tanstack/react-query";
import {motion} from "framer-motion";
import {Activity, ArrowUpRight, CarFront, Timer, TrafficCone} from "lucide-react";
import {api} from "@/lib/api";
import type {Overview} from "@/lib/types";
import {MetricCard} from "@/components/metric-card";
import {PageHeading} from "@/components/page-heading";

export default function AnalyticsPage() {
  const overview = useQuery({queryKey: ["overview"], queryFn: () => api<Overview>("/api/v1/overview")});
  return <main className="page"><PageHeading eyebrow="Traffic intelligence" title="Phân tích giao thông" subtitle="Lưu lượng, hướng di chuyển, tốc độ, làn đường và cảnh báo vi phạm" actions={<button className="button">24 giờ gần nhất</button>}/>
    <motion.section className="metrics" initial={{opacity: 0, y: 8}} animate={{opacity: 1, y: 0}}>
      <MetricCard label="Tổng lượt" value={overview.data?.events_today ?? 0} detail="Sự kiện hôm nay"/><MetricCard label="Biển số hợp lệ" value={overview.data?.plates_today ?? 0} detail="Qua bộ validator" tone="var(--accent-2)"/><MetricCard label="AI FPS" value={(overview.data?.ai_fps ?? 0).toFixed(1)} detail="Tổng throughput" tone="var(--blue)"/><MetricCard label="Vi phạm" value="0" detail="Sai chiều / dừng đỗ" tone="var(--danger)"/>
    </motion.section>
    <div className="split"><section className="panel"><div className="panel-header"><h2 className="panel-title">Lưu lượng theo giờ</h2><Activity size={17} className="online"/></div><TrafficChart/></section><aside className="panel"><div className="panel-header"><h2 className="panel-title">Chỉ số vận hành</h2><ArrowUpRight size={17} className="online"/></div><div style={{padding: 18, display: "grid", gap: 12}}><Insight icon={<CarFront/>} label="Phương tiện chủ đạo" value="Đang thu thập"/><Insight icon={<Timer/>} label="Tốc độ trung bình" value="Cần calibration"/><Insight icon={<TrafficCone/>} label="Làn đông nhất" value="Chưa thiết lập ROI"/></div></aside></div>
  </main>;
}

function TrafficChart() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let dispose = () => {};
    void import("echarts").then((echarts) => {
      if (!ref.current) return;
      const chart = echarts.init(ref.current);
      chart.setOption({
        backgroundColor: "transparent",
        grid: {left: 42, right: 20, top: 28, bottom: 35},
        tooltip: {trigger: "axis"},
        xAxis: {type: "category", data: ["00", "03", "06", "09", "12", "15", "18", "21", "24"], axisLine: {lineStyle: {color: "#273544"}}, axisLabel: {color: "#7f8fa3"}},
        yAxis: {type: "value", splitLine: {lineStyle: {color: "#1c2938"}}, axisLabel: {color: "#7f8fa3"}},
        series: [{name: "Phương tiện", type: "line", smooth: true, symbol: "none", data: [4, 3, 9, 22, 31, 28, 42, 24, 8], lineStyle: {color: "#40e0b6", width: 3}, areaStyle: {color: {type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{offset: 0, color: "rgba(64,224,182,.28)"}, {offset: 1, color: "rgba(64,224,182,0)"}]}}}],
      });
      const onResize = () => chart.resize();
      window.addEventListener("resize", onResize);
      dispose = () => {window.removeEventListener("resize", onResize); chart.dispose();};
    });
    return () => dispose();
  }, []);
  return <div ref={ref} style={{height: 360}} aria-label="Biểu đồ lưu lượng giao thông"/>;
}

function Insight({icon, label, value}: {icon: React.ReactNode; label: string; value: string}) {return <div className="metric"><div style={{color: "var(--accent)", marginBottom: 10}}>{icon}</div><div className="metric-label">{label}</div><div style={{marginTop: 6, fontWeight: 700}}>{value}</div></div>;}
