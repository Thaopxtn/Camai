import {PlaybackClient} from "./playback-client";

export default async function PlaybackPage({searchParams}: {searchParams: Promise<{event?: string}>}) {
  const {event = ""} = await searchParams;
  return <PlaybackClient eventId={event}/>;
}
