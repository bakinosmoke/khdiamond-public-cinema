import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import Hls from 'hls.js';
import {
  ArrowLeft,
  FastForward,
  Film,
  HardDrive,
  Maximize,
  Play,
  Radio,
  Rewind,
  RotateCcw,
  Tv,
} from 'lucide-react';
import {
  fetchMediaDetail,
  fetchPlaybackInfo,
  liveHlsPlaylistUrl,
  mediaFileStreamUrl,
  resolveApiUrl,
} from '../api';
import FastDownloadButton from '../components/FastDownloadButton';
import { Alert, Badge, ErrorState, LoadingState, Spinner } from '../components/ui';
import { getWatchProgress, saveWatchProgress } from '../settings';
import type { MediaDetail, PlaybackInfoResponse } from '../types';
import { displayTitle, formatBytes } from '../utils';

const SPEEDS = [0.75, 1, 1.25, 1.5, 2];

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }
  return `${m}:${String(rem).padStart(2, '0')}`;
}

export default function Watch() {
  const { id } = useParams<{ id: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const episodeId = searchParams.get('episode');

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const autoPlayAfterSwitchRef = useRef<boolean>(false);
  const speedRef = useRef<number>(1);

  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [playback, setPlayback] = useState<PlaybackInfoResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [playerError, setPlayerError] = useState<string | null>(null);
  const [bufferingStream, setBufferingStream] = useState(false);

  const [mode, setMode] = useState<'local' | 'live'>('local');
  const [liveQuality, setLiveQuality] = useState('720');
  const [speed, setSpeed] = useState(1);
  const [resumePrompt, setResumePrompt] = useState<number | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const progressKey = useMemo(
    () => (id ? `${id}${episodeId ? `:${episodeId}` : ''}` : ''),
    [id, episodeId],
  );

  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoading(true);
    setError(null);
    setPlayerError(null);

    Promise.all([fetchMediaDetail(id), fetchPlaybackInfo(id, episodeId)])
      .then(([det, pb]) => {
        if (!active) return;
        setDetail(det);
        setPlayback(pb);

        // Prefer local disk playback whenever any local file exists on disk
        // (clean MP4 uses native HTTP 206 Range; MPEG-TS-in-MP4 uses local hls.js transmuxing!)
        const usableLocal = pb.local_files.find((f) => !f.is_mpegts_in_mp4) ?? pb.local_files[0];
        if (usableLocal) {
          setMode('local');
        } else if (pb.can_live_stream) {
          setMode('live');
        }

        const saved = getWatchProgress(`${id}${episodeId ? `:${episodeId}` : ''}`);
        setResumePrompt(saved ? saved.position : null);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [id, episodeId, reloadTick]);

  const activeLocal = useMemo(() => {
    if (!playback || playback.local_files.length === 0) return null;
    return playback.local_files.find((f) => !f.is_mpegts_in_mp4) ?? playback.local_files[0];
  }, [playback]);

  // Attach video source (Local HTTP 206 Range MP4 OR Live HLS Proxy via hls.js / Safari native)
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !playback || !id) return;

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }
    setPlayerError(null);

    const applyPendingState = () => {
      video.playbackRate = speedRef.current;
      if (pendingSeekRef.current != null && pendingSeekRef.current > 0) {
        const target = pendingSeekRef.current;
        pendingSeekRef.current = null;
        try {
          video.currentTime = target;
        } catch {
          // Will apply on canplay if metadata wasn't ready
        }
      }
      if (autoPlayAfterSwitchRef.current) {
        autoPlayAfterSwitchRef.current = false;
        video.play().catch(() => {});
      }
    };

    if (mode === 'local' && activeLocal) {
      if (activeLocal.is_mpegts_in_mp4 && activeLocal.local_hls_url && Hls.isSupported()) {
        // Local MPEG-TS file (downloaded when ffmpeg was absent) -> instant local hls.js transmux!
        const localPlaylist = resolveApiUrl(activeLocal.local_hls_url);
        setBufferingStream(false);
        const startPos =
          pendingSeekRef.current != null && pendingSeekRef.current > 0
            ? pendingSeekRef.current
            : -1;
        const hls = new Hls({
          enableWorker: true,
          startPosition: startPos,
          maxBufferLength: 30,
          maxMaxBufferLength: 90,
        });
        hlsRef.current = hls;
        hls.loadSource(localPlaylist);
        hls.attachMedia(video);
        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          video.playbackRate = speedRef.current;
          if (pendingSeekRef.current != null && pendingSeekRef.current > 0) {
            const target = pendingSeekRef.current;
            pendingSeekRef.current = null;
            try {
              video.currentTime = target;
            } catch {
              // startPosition handles initial position
            }
          }
          autoPlayAfterSwitchRef.current = false;
          video.play().catch(() => {});
        });
        return () => {
          hls.destroy();
          if (hlsRef.current === hls) hlsRef.current = null;
        };
      }

      setBufferingStream(false);
      video.src = mediaFileStreamUrl(activeLocal.file_id);
      video.addEventListener('loadedmetadata', applyPendingState, { once: true });
      video.load();
      return () => {
        video.removeEventListener('loadedmetadata', applyPendingState);
      };
    }

    if (mode === 'live' && playback.can_live_stream) {
      const playlistUrl = liveHlsPlaylistUrl(id, episodeId, liveQuality);
      setBufferingStream(true);

      if (Hls.isSupported()) {
        const startPos =
          pendingSeekRef.current != null && pendingSeekRef.current > 0
            ? pendingSeekRef.current
            : -1;
        const hls = new Hls({
          enableWorker: true,
          startPosition: startPos,
          maxBufferLength: 30,
          maxMaxBufferLength: 90,
          fragLoadingTimeOut: 45000,
          manifestLoadingTimeOut: 45000,
        });
        hlsRef.current = hls;
        hls.loadSource(playlistUrl);
        hls.attachMedia(video);
        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          setBufferingStream(false);
          video.playbackRate = speedRef.current;
          if (pendingSeekRef.current != null && pendingSeekRef.current > 0) {
            const target = pendingSeekRef.current;
            pendingSeekRef.current = null;
            try {
              video.currentTime = target;
            } catch {
              // startPosition already instructed hls.js where to begin
            }
          }
          autoPlayAfterSwitchRef.current = false;
          video.play().catch(() => {});
        });
        hls.on(Hls.Events.ERROR, (_evt, data) => {
          if (data.fatal) {
            setBufferingStream(false);
            if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
              setPlayerError(
                'Live stream could not reach KhDiamond or shared account needs re-sync. Click Reload or try another quality.',
              );
            } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
              hls.recoverMediaError();
            } else {
              setPlayerError('Playback error occurred on live stream.');
            }
          }
        });
      } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
        // iOS / macOS Safari native HLS
        video.src = playlistUrl;
        video.addEventListener(
          'loadedmetadata',
          () => {
            setBufferingStream(false);
            applyPendingState();
          },
          { once: true },
        );
      } else {
        setBufferingStream(false);
        setPlayerError('Your browser does not support MSE/HLS playback. Use Fast Download below to watch locally.');
      }
    }

    return () => {
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
    };
  }, [mode, activeLocal, playback, id, episodeId, liveQuality]);

  // Apply playback speed
  useEffect(() => {
    speedRef.current = speed;
    if (videoRef.current) {
      videoRef.current.playbackRate = speed;
    }
  }, [speed]);

  // Keyboard shortcuts: Space, ArrowLeft, ArrowRight, F, M
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      const v = videoRef.current;
      if (!v) return;

      if (e.code === 'Space') {
        e.preventDefault();
        if (v.paused) v.play().catch(() => {});
        else v.pause();
      } else if (e.code === 'ArrowLeft') {
        e.preventDefault();
        v.currentTime = Math.max(0, v.currentTime - 10);
      } else if (e.code === 'ArrowRight') {
        e.preventDefault();
        v.currentTime = Math.min(v.duration || v.currentTime + 10, v.currentTime + 10);
      } else if (e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        if (document.fullscreenElement) {
          document.exitFullscreen().catch(() => {});
        } else {
          v.requestFullscreen?.().catch(() => {});
        }
      } else if (e.key === 'm' || e.key === 'M') {
        e.preventDefault();
        v.muted = !v.muted;
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  function seekRelative(delta: number) {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = Math.max(0, v.currentTime + delta);
  }

  function preservePositionBeforeSwitch() {
    const v = videoRef.current;
    if (v && Number.isFinite(v.currentTime) && v.currentTime > 1) {
      pendingSeekRef.current = v.currentTime;
      autoPlayAfterSwitchRef.current = !v.paused;
    }
  }

  function handleResume() {
    const v = videoRef.current;
    if (resumePrompt != null) {
      if (v && v.readyState >= 1) {
        v.currentTime = resumePrompt;
        v.play().catch(() => {});
      } else {
        pendingSeekRef.current = resumePrompt;
        autoPlayAfterSwitchRef.current = true;
      }
      setResumePrompt(null);
    }
  }

  if (loading && !detail) {
    return (
      <div className="page">
        <LoadingState label="Preparing cinema player…" />
      </div>
    );
  }

  if (error || !detail || !playback || !id) {
    return (
      <div className="page">
        <ErrorState
          message={error ?? 'Movie not found'}
          onRetry={() => setReloadTick((k) => k + 1)}
        />
      </div>
    );
  }

  const { media, episodes } = detail;
  const isSeries = media.content_type.toUpperCase() === 'TV_SERIES';
  const currentEpisode = episodeId ? episodes.find((ep) => ep.id === episodeId) : null;
  const hasAnySource = Boolean(activeLocal || playback.can_live_stream);

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <div className="row" style={{ gap: 8, marginBottom: 10 }}>
            <button className="btn btn--ghost btn--sm" onClick={() => navigate(-1)}>
              <ArrowLeft size={14} /> Back
            </button>
            <Link to={`/media/${media.id}`} className="btn btn--ghost btn--sm">
              Movie details
            </Link>
          </div>
          <h1 className="page__title">
            {displayTitle(media)}
            {currentEpisode ? ` · ${currentEpisode.identity_code}` : ''}
          </h1>
          <p className="page__sub">
            {currentEpisode?.title ||
              media.title_english ||
              (media.year ? `Released ${media.year}` : 'Public Cinema Player')}
          </p>
        </div>

        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <FastDownloadButton
            mediaId={media.id}
            episodeId={episodeId}
            readyFileId={activeLocal?.file_id ?? null}
            quality={liveQuality}
            variant="primary"
            label="Download Movie"
            onFileReady={() => setReloadTick((k) => k + 1)}
          />
        </div>
      </div>

      {resumePrompt != null ? (
        <div
          className="card"
          style={{
            padding: '12px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            flexWrap: 'wrap',
            borderColor: 'var(--primary)',
          }}
        >
          <span style={{ fontSize: 14 }}>
            Continue watching from <strong>{formatClock(resumePrompt)}</strong>?
          </span>
          <div className="row" style={{ gap: 8 }}>
            <button className="btn btn--primary btn--sm" onClick={handleResume}>
              <Play size={14} /> Resume {formatClock(resumePrompt)}
            </button>
            <button
              className="btn btn--ghost btn--sm"
              onClick={() => setResumePrompt(null)}
            >
              Start over
            </button>
          </div>
        </div>
      ) : null}

      {playerError ? <Alert kind="error">{playerError}</Alert> : null}

      {!hasAnySource ? (
        <div className="card" style={{ padding: 32, textAlign: 'center' }}>
          <Film size={32} style={{ opacity: 0.6, marginBottom: 8 }} />
          <h2 style={{ margin: '0 0 8px' }}>No playable stream available yet</h2>
          <p className="muted" style={{ margin: 0 }}>
            This title has not been downloaded to local storage and no active shared account is mapped to it yet.
          </p>
        </div>
      ) : (
        <div className="card" style={{ overflow: 'hidden', background: '#05060a' }}>
          <div style={{ position: 'relative', width: '100%', aspectRatio: '16 / 9', background: '#000' }}>
            <video
              ref={videoRef}
              controls
              playsInline
              preload="metadata"
              poster={media.backdrop_url || media.poster_url || undefined}
              style={{ width: '100%', height: '100%', display: 'block', background: '#000' }}
              onTimeUpdate={(e) => {
                const v = e.currentTarget;
                if (progressKey && !v.paused) {
                  saveWatchProgress(progressKey, v.currentTime, v.duration);
                }
              }}
              onError={() => {
                if (mode === 'local' && activeLocal?.is_mpegts_in_mp4 && playback.can_live_stream) {
                  // Smooth auto-fallback if legacy local .mp4 was raw MPEG-TS before remux
                  setMode('live');
                } else if (mode === 'local' && activeLocal?.is_mpegts_in_mp4) {
                  setPlayerError(
                    'This local .mp4 file uses an older MPEG-TS container. Run ./start_termux.sh (with ffmpeg installed) to auto-remux it for browser playback, or click Download Movie to play in VLC/MX Player.',
                  );
                }
              }}
            />
            {bufferingStream ? (
              <div
                style={{
                  position: 'absolute',
                  inset: 0,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 10,
                  background: 'rgba(0,0,0,0.55)',
                  pointerEvents: 'none',
                }}
              >
                <Spinner />
                <span style={{ fontSize: 13, color: '#fff' }}>
                  Connecting to shared account stream…
                </span>
              </div>
            ) : null}
          </div>

          {/* Player Controls & Source Bar */}
          <div
            style={{
              padding: '12px 16px',
              background: 'var(--surface)',
              borderTop: '1px solid var(--border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
              flexWrap: 'wrap',
            }}
          >
            {/* Source switcher */}
            <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              {activeLocal ? (
                <button
                  type="button"
                  className={`btn btn--sm ${mode === 'local' ? 'btn--primary' : 'btn--ghost'}`}
                  onClick={() => {
                    if (mode !== 'local') {
                      preservePositionBeforeSwitch();
                      setMode('local');
                    }
                  }}
                >
                  <HardDrive size={14} /> Local Fast MP4 ({formatBytes(activeLocal.file_size_bytes)})
                </button>
              ) : null}
              {playback.can_live_stream ? (
                <button
                  type="button"
                  className={`btn btn--sm ${mode === 'live' ? 'btn--primary' : 'btn--ghost'}`}
                  onClick={() => {
                    if (mode !== 'live') {
                      preservePositionBeforeSwitch();
                      setMode('live');
                    }
                  }}
                >
                  <Radio size={14} /> Shared Pool Live Stream
                </button>
              ) : null}
              {mode === 'live' && playback.can_live_stream ? (
                <select
                  className="input"
                  style={{ width: 96, padding: '5px 8px', height: 32 }}
                  value={liveQuality}
                  onChange={(e) => {
                    preservePositionBeforeSwitch();
                    setLiveQuality(e.target.value);
                  }}
                  aria-label="Stream quality"
                >
                  <option value="1080">1080p</option>
                  <option value="720">720p</option>
                  <option value="480">480p</option>
                  <option value="360">360p</option>
                </select>
              ) : null}
            </div>

            {/* Quick seek, speed & fullscreen */}
            <div className="row" style={{ gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() => seekRelative(-10)}
                title="Rewind 10s (←)"
              >
                <Rewind size={14} /> -10s
              </button>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() => seekRelative(10)}
                title="Forward 10s (→)"
              >
                <FastForward size={14} /> +10s
              </button>

              <div className="row" style={{ gap: 4, marginLeft: 4 }}>
                {SPEEDS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    className={`btn btn--sm ${speed === s ? 'btn--primary' : 'btn--ghost'}`}
                    style={{ padding: '4px 8px', minWidth: 0 }}
                    onClick={() => setSpeed(s)}
                  >
                    {s}×
                  </button>
                ))}
              </div>

              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() => videoRef.current?.requestFullscreen?.().catch(() => {})}
                title="Fullscreen (F)"
              >
                <Maximize size={14} />
              </button>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() => {
                  preservePositionBeforeSwitch();
                  setReloadTick((k) => k + 1);
                }}
                title="Reload stream"
              >
                <RotateCcw size={14} />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Episode selector for TV Series */}
      {isSeries && episodes.length > 0 ? (
        <div className="card">
          <div className="card__title">
            <Tv size={16} /> Episodes ({episodes.length})
          </div>
          <div className="card__body">
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {episodes.map((ep) => {
                const active = ep.id === episodeId;
                return (
                  <button
                    key={ep.id}
                    type="button"
                    className={`btn btn--sm ${active ? 'btn--primary' : 'btn--ghost'}`}
                    onClick={() => setSearchParams({ episode: ep.id })}
                  >
                    <Badge tone={active ? 'blue' : 'gray'}>{ep.identity_code}</Badge>
                    <span>{ep.title || ep.episode_label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
