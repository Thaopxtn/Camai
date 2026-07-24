"use client";

import Link from "next/link";
import {useQuery} from "@tanstack/react-query";
import {ArrowLeft, Clock3, PlayCircle} from "lucide-react";
import {api} from "@/lib/api";
import type {PlaybackSession} from "@/lib/types";
import {formatDate} from "@/lib/utils";

export function PlaybackClient({eventId}: {eventId: string}) {
  const playback = useQuery({
    queryKey: ["playback", eventId],
    queryFn: () => api<PlaybackSession>(`/api/v1/events/${eventId}/playback`, {method: "POST"}),
    enabled: Boolean(eventId),
    retry: false,
  });

  return <main className="page">
    <div className="page-heading">
      <div><div className="eyebrow">NVR PLAYBACK</div><h1>Xem lại theo sự kiện</h1><p className="subtitle">CamAI mở đúng camera và khoảng thời gian đã lưu trong metadata.</p></div>
      <Link className="button" href="/events"><ArrowLeft size={15}/> Quay lại sự kiện</Link>
    </div>
    <section className="panel playback-panel">
      {playback.isPending && <div className="playback-state"><PlayCircle size={52}/><strong>Đang yêu cầu bản ghi từ NVR…</strong></div>}
      {playback.isError && <div className="playback-state error"><strong>Không mở được playback</strong><span>{playback.error.message}</span></div>}
      {playback.data && <>
        <div className="panel-header"><h2 className="panel-title">Sự kiện {playback.data.event_id.slice(0, 8)}</h2><span className="tag"><Clock3 size={13}/>{formatDate(playback.data.start_at)} — {formatDate(playback.data.end_at)}</span></div>
        <div className="playback-frame"><iframe src={playback.data.stream_url} title="NVR event playback" allow="autoplay; fullscreen"/></div>
      </>}
    </section>
  </main>;
}
