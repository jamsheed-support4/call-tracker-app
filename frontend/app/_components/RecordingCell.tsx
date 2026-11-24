"use client";
import { useEffect, useRef, useState } from "react";
import { getRecordingBlob, isUnauthorized, type Call } from "@/lib/api";
import Badge from "./Badge";
import Icon from "./Icon";
import { isNoRecordingCall } from "./format";

// The <audio> currently playing across every row, so starting one pauses the other.
let nowPlaying: HTMLAudioElement | null = null;

// How long after a call a missing recording still counts as "on its way"; the
// health report uses the same hour.
const UPLOAD_GRACE_MS = 60 * 60 * 1000;

export default function RecordingCell({ call }: { call: Call }) {
  // Read once per row mount, not on every render.
  const [mountedAt] = useState(() => Date.now());
  // The backend's verdict (WhatsApp: "pending" only while the phone records
  // WhatsApp calls and the call ended under 30 minutes ago).
  switch (call.recording_state) {
    case "uploaded":
      return <RecordingPlayer call={call} />;
    case "pending":
      return <Badge tone="warning">Pending</Badge>;
    case "no_recording":
      return <Badge>No recording</Badge>;
    case "not_found":
      return <Badge tone="danger">Not found</Badge>;
    case "too_large":
      return <Badge tone="danger">Too large</Badge>;
    case "withheld": {
      // WhatsApp audio the backend never stored (privacy), so no player: a Cube-only
      // call ("No confirmed call"), or a file that couldn't be trimmed to the call.
      const reason = call.recording_reason ?? "No confirmed call";
      const label =
        reason === "Couldn't trim recording"
          ? "Recording withheld — couldn't trim"
          : "Recording withheld — call not confirmed";
      return (
        <span title={reason}>
          <Badge className="normal-case">{label}</Badge>
        </span>
      );
    }
    case "none":
      return <span className="text-body text-muted">—</span>;
  }
  // Older backends without recording_state:
  const whatsapp = call.channel === "whatsapp";
  if (call.recording_status === "not_needed" || (isNoRecordingCall(call) && call.recording_status !== "uploaded"))
    return <span className="text-body text-muted">—</span>;
  // WhatsApp calls are recorded by Cube ACR, which the app can only pick up if it
  // is installed and caught the call; the backend never hears "not found", so a
  // call still without audio an hour later is treated as not recorded: "—", like a missed call.
  if (whatsapp && (call.recording_status === "not_found" || (call.recording_status === "pending" && pastGrace(call, mountedAt))))
    return <span className="text-body text-muted">—</span>;
  if (call.recording_status === "not_found") return <Badge tone="danger">Not found</Badge>;
  // Over the server's upload size limit; the phone no longer retries it.
  if (call.recording_status === "too_large") return <Badge tone="danger">Too large</Badge>;
  if (call.recording_status !== "uploaded") return <Badge tone="warning">Pending</Badge>;
  return <RecordingPlayer call={call} />;
}

// Whether the call ended more than UPLOAD_GRACE_MS before `now`.
function pastGrace(call: Call, now: number): boolean {
  if (!call.started_at) return true;
  const ended = Date.parse(call.started_at) + call.duration_sec * 1000;
  return now - ended > UPLOAD_GRACE_MS;
}

// Nothing is fetched until Play or Download is clicked; the blob is then kept for
// replays and downloads, and its object URL is revoked on end, reload and unmount.
function RecordingPlayer({ call }: { call: Call }) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const blobRef = useRef<Blob | null>(null);
  const urlRef = useRef<string | null>(null); // object URL currently on the <audio>
  const alive = useRef(true); // ignore fetches that finish after the row unmounts
  const [fetching, setFetching] = useState<"play" | "download" | null>(null);
  const [playing, setPlaying] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [duration, setDuration] = useState(0);
  const [loaded, setLoaded] = useState(false); // a source is on the <audio> (shows the seek bar)
  const [error, setError] = useState<string | null>(null);

  // Point the player at a new object URL (or none), revoking the previous one.
  const setSource = (url: string | null) => {
    const audio = audioRef.current;
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = url;
    setLoaded(url !== null);
    setElapsed(0);
    setDuration(0);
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
      if (!isUnauthorized(e)) setError("Couldn't load recording"); // 401 → already redirecting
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
    <div className="flex items-center gap-[8px]">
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
        onDurationChange={(e) => {
          // Fall back to the logged call length if the file doesn't report one.
          const d = e.currentTarget.duration;
          setDuration(Number.isFinite(d) && d > 0 ? d : call.duration_sec);
        }}
        onEnded={() => {
          setPlaying(false);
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
        title={playing ? "Pause recording" : "Play recording"}
        aria-label={playing ? "Pause recording" : "Play recording"}
        className="flex size-[36px] shrink-0 items-center justify-center rounded-control bg-primary-tint text-primary-ink transition-colors hover:bg-primary hover:text-white disabled:opacity-50 disabled:hover:bg-primary-tint disabled:hover:text-primary-ink"
      >
        {fetching === "play" ? (
          <span className="size-[14px] animate-spin rounded-full border-2 border-primary-ink border-t-transparent" />
        ) : (
          <Icon name={playing ? "pause" : "play"} size="md" />
        )}
      </button>
      {loaded && (
        <>
          <SeekBar
            value={Math.min(elapsed, duration)}
            max={duration}
            onSeek={(t) => {
              if (audioRef.current) audioRef.current.currentTime = t;
              setElapsed(t);
            }}
          />
          <span className="whitespace-nowrap text-small tabular-nums text-muted">
            {formatClock(elapsed)} / {formatClock(duration)}
          </span>
        </>
      )}
      <button
        onClick={download}
        disabled={fetching !== null}
        title="Download recording"
        aria-label="Download recording"
        className="flex size-[36px] shrink-0 items-center justify-center rounded-control bg-muted-tint text-muted-ink transition-colors hover:text-ink disabled:opacity-50"
      >
        {fetching === "download" ? (
          <span className="size-[14px] animate-spin rounded-full border-2 border-muted-ink border-t-transparent" />
        ) : (
          <Icon name="download" size="md" />
        )}
      </button>
      {error && <span className="text-small text-danger-ink">{error}</span>}
    </div>
  );
}

// Thin track that fills as it plays; click or drag anywhere to seek.
function SeekBar({ value, max, onSeek }: { value: number; max: number; onSeek: (t: number) => void }) {
  const pct = max > 0 ? (value / max) * 100 : 0;
  return (
    <input
      type="range"
      min={0}
      max={max || 0}
      step={0.1}
      value={value}
      disabled={max <= 0} // until the file reports its length
      onChange={(e) => onSeek(Number(e.target.value))}
      aria-label="Seek recording"
      aria-valuetext={`${formatClock(value)} of ${formatClock(max)}`}
      // Filled part is a gradient on the track itself (primary over the hairline).
      style={{
        background: `linear-gradient(to right, var(--color-primary) ${pct}%, var(--color-line) ${pct}%)`,
      }}
      className="h-[4px] w-32 cursor-pointer appearance-none rounded-full disabled:cursor-default disabled:opacity-50
        [&::-moz-range-thumb]:h-3 [&::-moz-range-thumb]:w-3 [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:bg-primary
        [&::-moz-range-track]:bg-transparent
        [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-primary"
    />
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
