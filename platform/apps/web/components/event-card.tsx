"use client";

import {CarFront, Download, Play, ScanSearch} from "lucide-react";
import Image from "next/image";
import type {EventItem} from "@/lib/types";
import {formatDate} from "@/lib/utils";

export function EventCard({event}: {event: EventItem}) {
  return <article className="event-card">
    <div className="event-image">
      {event.snapshot_url ? <Image src={event.snapshot_url} alt={`Phương tiện ${event.plate_text}`} fill sizes="(max-width: 900px) 100vw, 25vw" unoptimized/> : <CarFront size={48}/>} 
      {event.plate_text && <div className="plate-badge">{event.plate_text}</div>}
      {event.watchlist !== "none" && <div className="watch-badge">{event.watchlist}</div>}
    </div>
    <div className="event-body">
      <div className="event-main"><strong>{event.plate_text || "Chưa đọc biển"}</strong><span className="confidence">{Math.round(event.ocr_score * 100)}%</span></div>
      <div className="event-info"><span>{event.vehicle_type} · {event.vehicle_color}</span>{event.province_name && <span>{event.province_name}</span>}<span>{event.camera_name} · {event.camera_location}</span><span>{formatDate(event.occurred_at)}</span></div>
    </div>
    <div className="event-actions"><a className="button" href={event.playback_url ?? "#"} aria-disabled={!event.playback_url}><Play size={13}/> Playback</a><button className="button"><ScanSearch size={13}/> Chi tiết</button><button className="button"><Download size={13}/></button></div>
  </article>;
}
