"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getRecordingBlob, clearToken, type Call } from "@/lib/api";

// The <audio> currently playing across every row, so starting one pauses the other.
let nowPlaying: HTMLAudioElement | null = null;

export default function RecordingCell({ call }: { call: Call }) {
  if (call.recording_status === "not_needed")
    return <span className="text-xs text-slate-400">—</span>;
  if (call.recording_status === "not_found")
    return <span className="text-xs text-red-500">Not found</span>;
  if (call.recording_status !== "uploaded")
    return <span className="text-xs text-amber-600">Pending</span>;
  return <RecordingPlayer call={call} />;
}

// Nothing is fetched until Play or Download is clicked; the blob is then kept for
// replays and downloads, and its object URL is revoked on end, reload and unmount.
function RecordingPlayer({ call }: { call: Call }) {
  const router = useRouter();
  const audioRef = useRef<HTMLAudioElement>(null);
  const blobRef = useRef<Blob | null>(null);
  const urlRef = useRef<string | null>(null); // object URL currently on the <audio>
  const alive = useRef(true); // ignore fetches that finish after the row unmounts
  const [fetching, setFetching] = useState<"play" | "download" | null>(null);
  const [playing, setPlaying] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Point the player at a new object URL (or none), revoking the previous one.
  const setSource = (url: string | null) => {
    const audio = audioRef.current;
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = url;
    if (!audio) return;
    if (url) audio.src = url;
    else audio.removeAttribute("src");
    audio.load();
  };

  useEffect(() => {
    alive.current = true;
    const audio = audioRef.current;
    return () => {
      alive.current = false;
      if (audio) {
        audio.pause();
        if (nowPlaying === audio) nowPlaying = null;
      }
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
      blobRef.current = null;
    };
  }, []);

  // The cached blob, fetched with the auth header on first use; null on failure.
  const loadBlob = async (purpose: "play" | "download"): Promise<Blob | null> => {
    if (blobRef.current) return blobRef.current;
    setFetching(purpose);
    try {
      const blob = await getRecordingBlob(call.id);
      if (!alive.current) return null;
      blobRef.current = blob;
      return blob;
    } catch (e) {
      if (!alive.current) return null;
      if (e instanceof Error && e.message === "unauthorized") {
        clearToken();
        router.push("/login");
      } else {
        setError("Couldn't load recording");
      }
      return null;
    } finally {
      if (alive.current) setFetching(null);
    }
  };

  const togglePlay = async () => {
    const audio = audioRef.current;
    if (!audio || fetching) return;
    if (!audio.paused) return audio.pause();
    setError(null);
    if (!urlRef.current) {
      const blob = await loadBlob("play");
      if (!blob) return;
      setSource(URL.createObjectURL(blob));
    }
    audio.play().catch((e: unknown) => {
      // NotAllowed: the browser wants a fresh click (blob is cached, so it's instant).
      // Abort: paused or reloaded before playback started. Neither is a real failure.
      const name = e instanceof DOMException ? e.name : "";
      if (alive.current && name !== "NotAllowedError" && name !== "AbortError") {
        setError("Can't play this recording");
      }
    });
  };

  const download = async () => {
    if (fetching) return;
    setError(null);
    const blob = await loadBlob("download");
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = recordingFilename(call);
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex items-center gap-2">
      <audio
        ref={audioRef}
        preload="none"
        className="hidden"
        onPlay={(e) => {
          const audio = e.currentTarget;
          if (nowPlaying && nowPlaying !== audio) nowPlaying.pause();
          nowPlaying = audio;
          setPlaying(true);
        }}
        onPause={(e) => {
          if (nowPlaying === e.currentTarget) nowPlaying = null;
          setPlaying(false);
        }}
        onTimeUpdate={(e) => setElapsed(e.currentTarget.currentTime)}
        onEnded={() => {
          setPlaying(false);
          setElapsed(0);
          setSource(null); // the cached blob makes a replay instant
        }}
        onError={() => {
          if (!urlRef.current) return; // clearing the source isn't a failure
          if (nowPlaying === audioRef.current) nowPlaying = null;
          setPlaying(false);
          setError("Can't play this recording");
          setSource(null);
        }}
      />
      <button
        onClick={togglePlay}
        disabled={fetching !== null}
        aria-label={playing ? "Pause recording" : "Play recording"}
        className="min-w-[4.5rem] rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
      >
        {fetching === "play" ? "Loading…" : playing ? "❚❚ Pause" : "▶ Play"}
      </button>
      <button
        onClick={download}
        disabled={fetching !== null}
        title="Download recording"
        aria-label="Download recording"
        className="rounded-full px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-50"
      >
        {fetching === "download" ? "…" : "↓"}
      </button>
      {error ? (
        <span className="text-xs text-red-500">{error}</span>
      ) : (playing || elapsed > 0) && (
        <span className="text-xs tabular-nums text-slate-400">{formatClock(elapsed)}</span>
      )}
    </div>
  );
}

// "<agent>_<YYYY-MM-DD>.m4a", the date being the call's day in India time.
function recordingFilename(call: Call): string {
  const agent = (call.agent_name || "").trim().replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "agent";
  const day = call.started_at
    ? new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date(call.started_at))
    : "undated";
  return `${agent}_${day}.m4a`;
}

function formatClock(sec: number): string {
  const s = Math.floor(sec);
  return `${Math.floor(s / 60)}:${(s % 60).toString().padStart(2, "0")}`;
}
