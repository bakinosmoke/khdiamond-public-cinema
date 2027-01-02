import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Hls from 'hls.js';
import {
  ArrowLeft,
  Check,
  Gauge,
  HardDrive,
  Lock,
  Maximize,
  Minimize,
  Pause,
  PictureInPicture2,
  Play,
  RotateCcw,
  RotateCw,
  Scaling,
  SlidersHorizontal,
  Sparkles,
  Unlock,
  Volume2,
  VolumeX,
  Wifi,
} from 'lucide-react';
import {
  cssBgUrl,
  liveHlsPlaylistUrl,
  mediaArtworkUrl,
  mediaFileStreamUrl,
  resolveApiUrl,
} from '../api';
import type { PlaybackLocalSource } from '../types';
import { Spinner } from './ui';

export interface CinemaPlayerProps {
  mediaId: string;
  episodeId: string | null;
  title: string;
  subtitle?: string | null;
  posterUrl?: string | null;
  localSource: PlaybackLocalSource | null;
  canLiveStream: boolean;
  initialAvailableQualities?: string[];
  initialResolvedQuality?: string | null;
  initialPosition?: number | null;
  onProgress?: (currentTime: number, duration: number) => void;
  onQualityChange?: (quality: string) => void;
  onBack?: () => void;
}

const SPEED_OPTIONS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];

const QUALITY_OPTIONS = [
  { value: 'auto', label: 'Auto', sub: 'Best up to 4K', badge: 'AUTO' },
  { value: '2160', label: '2160p', sub: '4K Ultra HD', badge: '4K' },
  { value: '1440', label: '1440p', sub: '2K QHD', badge: '2K' },
  { value: '1080', label: '1080p', sub: 'Full HD', badge: 'FHD' },
  { value: '720', label: '720p', sub: 'High Definition', badge: 'HD' },
  { value: '480', label: '480p', sub: 'Standard', badge: 'SD' },
  { value: '360', label: '360p', sub: 'Data Saver', badge: '360' },
];

function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '0:00';
  const total = Math.floor(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatQualityBadge(q: string | null | undefined, mode: 'local' | 'live'): string {
  if (!q) return mode === 'local' ? 'INSTANT HD' : 'AUTO HD';
  const clean = q.trim().toLowerCase();
  if (clean === '2160' || clean === '4k' || clean.startsWith('3840')) return '4K UHD';
  if (clean === '1440' || clean === '2k' || clean.startsWith('2560')) return '2K QHD';
  if (clean === '1080' || clean.startsWith('1920')) return '1080p FHD';
  if (clean === '720' || clean.startsWith('1280')) return '720p HD';
  if (clean === '480' || clean.startsWith('854')) return '480p';
  if (clean === '360' || clean.startsWith('640')) return '360p';
  if (clean === 'auto' || clean === 'best') return 'AUTO 4K';
  return q.toUpperCase();
}

export default function CinemaPlayer({
  mediaId,
  episodeId,
  title,
  subtitle,
  posterUrl,
  localSource,
  canLiveStream,
  initialAvailableQualities,
  initialResolvedQuality,
  initialPosition,
  onProgress,
  onQualityChange,
  onBack,
}: CinemaPlayerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const hideTimerRef = useRef<number | null>(null);
  const tapTimerRef = useRef<number | null>(null);
  const lastTapRef = useRef<{ time: number; side: 'left' | 'right' | 'center' }>({
    time: 0,
    side: 'center',
  });
  const pendingSeekRef = useRef<number | null>(initialPosition ?? null);
  const autoPlayAfterSwitchRef = useRef<boolean>(false);
  const speedRef = useRef<number>(1);

  const [mode, setMode] = useState<'local' | 'live'>(() =>
    localSource ? 'local' : 'live',
  );
  const [quality, setQuality] = useState<string>('auto');
  const [resolvedQuality, setResolvedQuality] = useState<string | null>(
    initialResolvedQuality ?? null,
  );
  const [availableQualities, setAvailableQualities] = useState<string[]>(
    initialAvailableQualities ?? [],
  );

  const [playing, setPlaying] = useState(false);
  const [buffering, setBuffering] = useState(false);
  const [playerError, setPlayerError] = useState<string | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [bufferedEnd, setBufferedEnd] = useState(0);
  const [showRemaining, setShowRemaining] = useState(false);

  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [fitCover, setFitCover] = useState(false);
  const [ambientGlow, setAmbientGlow] = useState(true);
  const [touchLocked, setTouchLocked] = useState(false);

  const [hudVisible, setHudVisible] = useState(true);
  const [openMenu, setOpenMenu] = useState<'quality' | 'speed' | null>(null);
  const [seekFlash, setSeekFlash] = useState<{ side: 'left' | 'right'; text: string } | null>(
    null,
  );
  const [hoverTime, setHoverTime] = useState<{ pct: number; time: number } | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    setMode(localSource ? 'local' : 'live');
  }, [mediaId, episodeId, localSource]);

  useEffect(() => {
    if (initialAvailableQualities && initialAvailableQualities.length > 0) {
      setAvailableQualities(initialAvailableQualities);
    }
  }, [initialAvailableQualities]);

  useEffect(() => {
    if (initialResolvedQuality) {
      setResolvedQuality(initialResolvedQuality);
    }
  }, [initialResolvedQuality]);

  useEffect(() => {
    if (initialPosition != null && initialPosition > 3) {
      const v = videoRef.current;
      if (v && v.readyState >= 1) {
        v.currentTime = initialPosition;
        v.play().catch(() => {});
      } else {
        pendingSeekRef.current = initialPosition;
        autoPlayAfterSwitchRef.current = true;
      }
    }
  }, [initialPosition]);

  const scheduleHideHud = useCallback(() => {
    if (hideTimerRef.current) {
      window.clearTimeout(hideTimerRef.current);
    }
    setHudVisible(true);
    hideTimerRef.current = window.setTimeout(() => {
      if (videoRef.current && !videoRef.current.paused) {
        setHudVisible(false);
      }
    }, 2800);
  }, []);

  useEffect(() => {
    if (!playing || openMenu !== null) {
      if (hideTimerRef.current) window.clearTimeout(hideTimerRef.current);
      setHudVisible(true);
      return;
    }
    scheduleHideHud();
    return () => {
      if (hideTimerRef.current) window.clearTimeout(hideTimerRef.current);
    };
  }, [playing, openMenu, scheduleHideHud]);

  // Fullscreen state listener
  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  // Attach Local Range MP4 / Local TS-HLS / Live HLS stream with fast prefetching
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }
    setPlayerError(null);

    const applyPending = () => {
      video.playbackRate = speedRef.current;
      if (pendingSeekRef.current != null && pendingSeekRef.current > 0) {
        const target = pendingSeekRef.current;
        pendingSeekRef.current = null;
        try {
          video.currentTime = target;
        } catch {
          // Handled by startPosition or next canplay
        }
      }
      if (autoPlayAfterSwitchRef.current) {
        autoPlayAfterSwitchRef.current = false;
        video.play().catch(() => {});
      }
    };

    if (mode === 'local' && localSource) {
      setResolvedQuality(localSource.quality || 'HD');
      if (localSource.is_mpegts_in_mp4 && localSource.local_hls_url && Hls.isSupported()) {
        const localM3u8 = resolveApiUrl(localSource.local_hls_url);
        setBuffering(false);
        const startPos =
          pendingSeekRef.current != null && pendingSeekRef.current > 0
            ? pendingSeekRef.current
            : -1;
        const hls = new Hls({
          enableWorker: true,
          startFragPrefetch: true,
          startPosition: startPos,
          maxBufferLength: 36,
          maxMaxBufferLength: 120,
          backBufferLength: 30,
        });
        hlsRef.current = hls;
        hls.loadSource(localM3u8);
        hls.attachMedia(video);
        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          applyPending();
        });
        return () => {
          hls.destroy();
          if (hlsRef.current === hls) hlsRef.current = null;
        };
      }

      setBuffering(false);
      video.src = mediaFileStreamUrl(localSource.file_id);
      video.addEventListener('loadedmetadata', applyPending, { once: true });
      video.load();
      return () => {
        video.removeEventListener('loadedmetadata', applyPending);
      };
    }

    if (mode === 'live' && canLiveStream) {
      const playlistUrl = liveHlsPlaylistUrl(mediaId, episodeId, quality);
      setBuffering(true);

      if (Hls.isSupported()) {
        const startPos =
          pendingSeekRef.current != null && pendingSeekRef.current > 0
            ? pendingSeekRef.current
            : -1;
        const hls = new Hls({
          enableWorker: true,
          startFragPrefetch: true,
          startPosition: startPos,
          maxBufferLength: 40,
          maxMaxBufferLength: 120,
          backBufferLength: 30,
          maxBufferHole: 0.5,
          nudgeMaxRetry: 6,
          fragLoadingTimeOut: 35000,
          manifestLoadingTimeOut: 30000,
          fragLoadingMaxRetry: 4,
        });
        hlsRef.current = hls;
        hls.loadSource(playlistUrl);
        hls.attachMedia(video);

        // Read resolved 4K/1080p/720p quality headers from playlist response
        hls.on(Hls.Events.LEVEL_LOADED, (_evt, data) => {
          const xhr = data.networkDetails as XMLHttpRequest | undefined;
          if (xhr && typeof xhr.getResponseHeader === 'function') {
            const rq = xhr.getResponseHeader('X-KhDiamond-Resolved-Quality');
            const aq = xhr.getResponseHeader('X-KhDiamond-Available-Qualities');
            if (rq) setResolvedQuality(rq);
            if (aq) {
              const tiers = aq
                .split(',')
                .map((x) => x.trim())
                .filter(Boolean);
              if (tiers.length > 0) setAvailableQualities(tiers);
            }
          }
        });

        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          setBuffering(false);
          applyPending();
        });

        hls.on(Hls.Events.ERROR, (_evt, data) => {
          if (!data.fatal) return;
          if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
            return;
          }
          setBuffering(false);
          if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
            setPlayerError(
              'Stream connection interrupted. Tap Retry or choose another quality tier.',
            );
          } else {
            setPlayerError('Playback error occurred. Tap Retry to reload stream.');
          }
        });
      } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
        video.src = playlistUrl;
        const onLoaded = () => {
          setBuffering(false);
          applyPending();
        };
        video.addEventListener('loadedmetadata', onLoaded, { once: true });
        return () => video.removeEventListener('loadedmetadata', onLoaded);
      } else {
        setBuffering(false);
        setPlayerError('This browser does not support HLS streaming. Use Download MP4 below.');
      }
    }

    return () => {
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
    };
  }, [mode, localSource, canLiveStream, mediaId, episodeId, quality, reloadNonce]);

  useEffect(() => {
    speedRef.current = speed;
    if (videoRef.current) {
      videoRef.current.playbackRate = speed;
    }
  }, [speed]);

  const preservePosition = useCallback(() => {
    const v = videoRef.current;
    if (v && Number.isFinite(v.currentTime) && v.currentTime > 1) {
      pendingSeekRef.current = v.currentTime;
      autoPlayAfterSwitchRef.current = !v.paused;
    }
  }, []);

  const togglePlay = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      v.play().catch(() => {});
    } else {
      v.pause();
    }
  }, []);

  const seekBy = useCallback((delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    const maxT = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : v.currentTime + 60;
    v.currentTime = Math.max(0, Math.min(maxT, v.currentTime + delta));
    setSeekFlash({
      side: delta < 0 ? 'left' : 'right',
      text: delta < 0 ? `${delta}s` : `+${delta}s`,
    });
    window.setTimeout(() => setSeekFlash(null), 580);
  }, []);

  const toggleMute = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    v.muted = !v.muted;
    setMuted(v.muted);
  }, []);

  const toggleFullscreen = useCallback(async () => {
    const container = containerRef.current;
    const video = videoRef.current as (HTMLVideoElement & {
      webkitEnterFullscreen?: () => void;
    }) | null;
    if (!container || !video) return;

    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
        return;
      }
      if (container.requestFullscreen) {
        await container.requestFullscreen();
        try {
          const orient = screen.orientation as ScreenOrientation & {
            lock?: (mode: string) => Promise<void>;
          };
          await orient?.lock?.('landscape');
        } catch {
          // Orientation lock optional on desktop/iOS
        }
        return;
      }
      if (typeof video.webkitEnterFullscreen === 'function') {
        video.webkitEnterFullscreen();
      }
    } catch {
      if (typeof video.webkitEnterFullscreen === 'function') {
        try {
          video.webkitEnterFullscreen();
        } catch {
          // Ignore
        }
      }
    }
  }, []);

  const togglePiP = useCallback(async () => {
    const v = videoRef.current;
    if (!v || !('pictureInPictureEnabled' in document)) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else {
        await v.requestPictureInPicture();
      }
    } catch {
      // Ignore unsupported PiP
    }
  }, []);

  // Keyboard shortcuts
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      if (e.code === 'Space' || e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        togglePlay();
      } else if (e.code === 'ArrowLeft' || e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        seekBy(-10);
      } else if (e.code === 'ArrowRight' || e.key === 'l' || e.key === 'L') {
        e.preventDefault();
        seekBy(10);
      } else if (e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        void toggleFullscreen();
      } else if (e.key === 'm' || e.key === 'M') {
        e.preventDefault();
        toggleMute();
      } else if (e.key === 'Escape' && openMenu) {
        setOpenMenu(null);
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [togglePlay, seekBy, toggleFullscreen, toggleMute, openMenu]);

  function handleStagePointerUp(e: React.MouseEvent<HTMLDivElement>) {
    if (openMenu) {
      setOpenMenu(null);
      return;
    }
    if (touchLocked) {
      setHudVisible((v) => !v);
      return;
    }

    const rect = e.currentTarget.getBoundingClientRect();
    const relX = (e.clientX - rect.left) / Math.max(1, rect.width);
    const side: 'left' | 'right' | 'center' =
      relX < 0.34 ? 'left' : relX > 0.66 ? 'right' : 'center';
    const now = Date.now();

    if (
      now - lastTapRef.current.time < 290 &&
      side !== 'center' &&
      lastTapRef.current.side === side
    ) {
      if (tapTimerRef.current) {
        window.clearTimeout(tapTimerRef.current);
        tapTimerRef.current = null;
      }
      lastTapRef.current = { time: 0, side: 'center' };
      seekBy(side === 'left' ? -10 : 10);
      scheduleHideHud();
      return;
    }

    lastTapRef.current = { time: now, side };
    const isTouchPointer = window.matchMedia?.('(pointer: coarse)').matches;

    if (isTouchPointer) {
      if (tapTimerRef.current) window.clearTimeout(tapTimerRef.current);
      tapTimerRef.current = window.setTimeout(() => {
        setHudVisible((prev) => {
          const next = !prev;
          if (next) scheduleHideHud();
          return next;
        });
      }, 240);
    } else {
      togglePlay();
      scheduleHideHud();
    }
  }

  function handleSelectQuality(nextQ: string) {
    setOpenMenu(null);
    if (mode !== 'live' && canLiveStream) {
      preservePosition();
      setMode('live');
    }
    if (nextQ !== quality) {
      preservePosition();
      setQuality(nextQ);
      onQualityChange?.(nextQ);
    }
  }

  function handleScrubClick(e: React.MouseEvent<HTMLDivElement>) {
    const v = videoRef.current;
    if (!v || !duration) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    v.currentTime = pct * duration;
    setCurrentTime(v.currentTime);
    scheduleHideHud();
  }

  function handleScrubHover(e: React.MouseEvent<HTMLDivElement>) {
    if (!duration) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    setHoverTime({ pct: pct * 100, time: pct * duration });
  }

  const progressPct = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0;
  const bufferedPct = duration > 0 ? Math.min(100, (bufferedEnd / duration) * 100) : 0;
  const activeBadgeText = useMemo(
    () => formatQualityBadge(resolvedQuality || quality, mode),
    [resolvedQuality, quality, mode],
  );
  const availSet = useMemo(() => new Set(availableQualities), [availableQualities]);

  return (
    <div
      ref={containerRef}
      className={`cplayer${isFullscreen ? ' cplayer--fs' : ''}${
        hudVisible || !playing || openMenu ? ' cplayer--hud' : ' cplayer--idle'
      }${ambientGlow ? ' cplayer--glow' : ''}`}
      onMouseMove={() => {
        if (!touchLocked) scheduleHideHud();
      }}
    >
      {ambientGlow && posterUrl && !isFullscreen ? (
        <div
          className="cplayer__ambient"
          style={{ backgroundImage: cssBgUrl(posterUrl, 960, mediaId, 'backdrop') }}
          aria-hidden="true"
        />
      ) : null}

      <div className="cplayer__viewport">
        <video
          ref={videoRef}
          playsInline
          preload="metadata"
          poster={posterUrl ? mediaArtworkUrl(mediaId, 'backdrop', 1280) : undefined}
          className={`cplayer__video${fitCover ? ' cplayer__video--cover' : ''}`}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onWaiting={() => setBuffering(true)}
          onPlaying={() => {
            setBuffering(false);
            setPlaying(true);
          }}
          onCanPlay={() => setBuffering(false)}
          onLoadedMetadata={(e) => {
            const v = e.currentTarget;
            if (Number.isFinite(v.duration)) setDuration(v.duration);
          }}
          onDurationChange={(e) => {
            const v = e.currentTarget;
            if (Number.isFinite(v.duration)) setDuration(v.duration);
          }}
          onTimeUpdate={(e) => {
            const v = e.currentTarget;
            setCurrentTime(v.currentTime);
            if (v.buffered && v.buffered.length > 0) {
              setBufferedEnd(v.buffered.end(v.buffered.length - 1));
            }
            if (!v.paused) {
              onProgress?.(v.currentTime, v.duration);
            }
          }}
          onVolumeChange={(e) => {
            const v = e.currentTarget;
            setVolume(v.volume);
            setMuted(v.muted);
          }}
          onError={() => {
            if (mode === 'local' && canLiveStream) {
              preservePosition();
              setMode('live');
            } else {
              setPlayerError('Unable to decode video stream. Tap Retry or Download MP4.');
            }
          }}
        />

        {/* Gesture & Click Stage */}
        <div
          className="cplayer__stage"
          onClick={handleStagePointerUp}
          aria-label="Video playback surface"
        />

        {/* Double-tap seek ripple toast */}
        {seekFlash ? (
          <div className={`cplayer__seek-toast cplayer__seek-toast--${seekFlash.side}`}>
            {seekFlash.side === 'left' ? <RotateCcw size={18} /> : <RotateCw size={18} />}
            <span>{seekFlash.text}</span>
          </div>
        ) : null}

        {/* Buffering glass pill */}
        {buffering && !playerError ? (
          <div className="cplayer__buffer" aria-live="polite">
            <Spinner />
            <span>Loading {activeBadgeText} stream…</span>
          </div>
        ) : null}

        {/* Error overlay inside player */}
        {playerError ? (
          <div className="cplayer__error">
            <p>{playerError}</p>
            <div className="row gap-sm">
              <button
                type="button"
                className="btn btn--primary btn--sm"
                onClick={() => {
                  preservePosition();
                  setPlayerError(null);
                  setReloadNonce((n) => n + 1);
                }}
              >
                <RotateCcw size={14} /> Retry Stream
              </button>
              {quality !== '720' && mode === 'live' ? (
                <button
                  type="button"
                  className="btn btn--glass btn--sm"
                  onClick={() => handleSelectQuality('720')}
                >
                  Switch to 720p HD
                </button>
              ) : null}
            </div>
          </div>
        ) : null}

        {/* Touch-Lock Floating Unlock Pill (Mobile protection) */}
        {touchLocked ? (
          <div className={`cplayer__lock-bar${hudVisible ? ' is-shown' : ''}`}>
            <button
              type="button"
              className="cplayer__glass-pill"
              onClick={(e) => {
                e.stopPropagation();
                setTouchLocked(false);
                scheduleHideHud();
              }}
            >
              <Lock size={14} />
              <span>Screen Locked · Tap to Unlock</span>
            </button>
          </div>
        ) : (
          <>
            {/* Top In-Video Mini-Icon Header */}
            <div className="cplayer__top" onClick={(e) => e.stopPropagation()}>
              <div className="cplayer__top-left">
                {onBack ? (
                  <button
                    type="button"
                    className="cplayer__icon-btn"
                    onClick={onBack}
                    title="Back"
                    aria-label="Back"
                  >
                    <ArrowLeft size={16} />
                  </button>
                ) : null}
                <div className="cplayer__titles">
                  <div className="cplayer__title">{title}</div>
                  {subtitle ? <div className="cplayer__sub">{subtitle}</div> : null}
                </div>
              </div>

              <div className="cplayer__top-right">
                <span className="cplayer__res-chip">{activeBadgeText}</span>

                <button
                  type="button"
                  className={`cplayer__icon-btn${fitCover ? ' is-active' : ''}`}
                  onClick={() => setFitCover((v) => !v)}
                  title={fitCover ? 'Fit full frame' : 'Fill wide screen'}
                  aria-label="Toggle aspect ratio fit"
                >
                  <Scaling size={15} />
                </button>

                <button
                  type="button"
                  className={`cplayer__icon-btn${ambientGlow ? ' is-active' : ''}`}
                  onClick={() => setAmbientGlow((v) => !v)}
                  title="Toggle cinema ambient glow"
                  aria-label="Toggle ambient glow"
                >
                  <Sparkles size={15} />
                </button>

                <button
                  type="button"
                  className="cplayer__icon-btn"
                  onClick={() => setTouchLocked(true)}
                  title="Lock screen controls"
                  aria-label="Lock controls"
                >
                  <Unlock size={15} />
                </button>
              </div>
            </div>

            {/* Center Translucent Glass Transport */}
            {!buffering && !playerError ? (
              <div className="cplayer__center" onClick={(e) => e.stopPropagation()}>
                <button
                  type="button"
                  className="cplayer__center-btn cplayer__center-btn--sm"
                  onClick={() => seekBy(-10)}
                  aria-label="Rewind 10 seconds"
                >
                  <RotateCcw size={18} />
                </button>
                <button
                  type="button"
                  className="cplayer__center-btn cplayer__center-btn--play"
                  onClick={togglePlay}
                  aria-label={playing ? 'Pause' : 'Play'}
                >
                  {playing ? <Pause size={24} /> : <Play size={24} className="cplayer__play-offset" />}
                </button>
                <button
                  type="button"
                  className="cplayer__center-btn cplayer__center-btn--sm"
                  onClick={() => seekBy(10)}
                  aria-label="Forward 10 seconds"
                >
                  <RotateCw size={18} />
                </button>
              </div>
            ) : null}

            {/* Floating In-Video Popover Menus (Quality up to 4K & Playback Speed) */}
            {openMenu === 'quality' ? (
              <div className="cplayer__popover" onClick={(e) => e.stopPropagation()}>
                <div className="cplayer__popover-head">
                  <span>Stream Quality</span>
                  <span className="cplayer__popover-tag">{activeBadgeText}</span>
                </div>
                <div className="cplayer__popover-list">
                  {localSource ? (
                    <button
                      type="button"
                      className={`cplayer__menu-item${mode === 'local' ? ' is-selected' : ''}`}
                      onClick={() => {
                        setOpenMenu(null);
                        if (mode !== 'local') {
                          preservePosition();
                          setMode('local');
                        }
                      }}
                    >
                      <div className="cplayer__menu-main">
                        <span className="cplayer__menu-label">Instant Local MP4</span>
                        <span className="cplayer__menu-sub">Zero buffering</span>
                      </div>
                      <span className="cplayer__menu-badge">FAST</span>
                      {mode === 'local' ? <Check size={14} /> : null}
                    </button>
                  ) : null}

                  {canLiveStream
                    ? QUALITY_OPTIONS.map((opt) => {
                        const isSelected = mode === 'live' && quality === opt.value;
                        const isSourceTier =
                          opt.value === 'auto' ||
                          availSet.size === 0 ||
                          availSet.has(opt.value);
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            className={`cplayer__menu-item${isSelected ? ' is-selected' : ''}`}
                            onClick={() => handleSelectQuality(opt.value)}
                          >
                            <div className="cplayer__menu-main">
                              <span className="cplayer__menu-label">{opt.label}</span>
                              <span className="cplayer__menu-sub">
                                {opt.sub}
                                {isSourceTier && opt.value !== 'auto' && availSet.has(opt.value)
                                  ? ' · Direct'
                                  : ''}
                              </span>
                            </div>
                            <span
                              className={`cplayer__menu-badge${
                                opt.value === '2160' ? ' is-4k' : ''
                              }`}
                            >
                              {opt.badge}
                            </span>
                            {isSelected ? <Check size={14} /> : null}
                          </button>
                        );
                      })
                    : null}
                </div>
              </div>
            ) : null}

            {openMenu === 'speed' ? (
              <div className="cplayer__popover cplayer__popover--compact" onClick={(e) => e.stopPropagation()}>
                <div className="cplayer__popover-head">
                  <span>Playback Speed</span>
                  <span className="cplayer__popover-tag">{speed}×</span>
                </div>
                <div className="cplayer__popover-list">
                  {SPEED_OPTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className={`cplayer__menu-item${speed === s ? ' is-selected' : ''}`}
                      onClick={() => {
                        setSpeed(s);
                        setOpenMenu(null);
                      }}
                    >
                      <span className="cplayer__menu-label">
                        {s === 1 ? '1× (Normal)' : `${s}×`}
                      </span>
                      {speed === s ? <Check size={14} /> : null}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            {/* Bottom Floating Liquid Glass Mini-Icon Control Dock */}
            <div className="cplayer__bottom" onClick={(e) => e.stopPropagation()}>
              {/* Scrubber Timeline */}
              <div
                className="cplayer__scrub"
                onClick={handleScrubClick}
                onMouseMove={handleScrubHover}
                onMouseLeave={() => setHoverTime(null)}
                role="slider"
                aria-label="Seek timeline"
                aria-valuemin={0}
                aria-valuemax={Math.floor(duration || 0)}
                aria-valuenow={Math.floor(currentTime)}
                tabIndex={0}
              >
                {hoverTime ? (
                  <div
                    className="cplayer__scrub-tip"
                    style={{ left: `${Math.max(4, Math.min(96, hoverTime.pct))}%` }}
                  >
                    {formatTime(hoverTime.time)}
                  </div>
                ) : null}
                <div className="cplayer__scrub-track">
                  <div
                    className="cplayer__scrub-buf"
                    style={{ width: `${bufferedPct}%` }}
                  />
                  <div
                    className="cplayer__scrub-fill"
                    style={{ width: `${progressPct}%` }}
                  >
                    <span className="cplayer__scrub-thumb" />
                  </div>
                </div>
              </div>

              {/* Mini-Icons Row */}
              <div className="cplayer__controls">
                <div className="cplayer__controls-left">
                  <button
                    type="button"
                    className="cplayer__icon-btn cplayer__icon-btn--primary"
                    onClick={togglePlay}
                    title={playing ? 'Pause (Space)' : 'Play (Space)'}
                    aria-label={playing ? 'Pause' : 'Play'}
                  >
                    {playing ? <Pause size={16} /> : <Play size={16} />}
                  </button>

                  <button
                    type="button"
                    className="cplayer__icon-btn cplayer__hide-xs"
                    onClick={() => seekBy(-10)}
                    title="Rewind 10s (←)"
                    aria-label="Rewind 10 seconds"
                  >
                    <RotateCcw size={15} />
                  </button>

                  <button
                    type="button"
                    className="cplayer__icon-btn cplayer__hide-xs"
                    onClick={() => seekBy(10)}
                    title="Forward 10s (→)"
                    aria-label="Forward 10 seconds"
                  >
                    <RotateCw size={15} />
                  </button>

                  <div className="cplayer__vol">
                    <button
                      type="button"
                      className="cplayer__icon-btn"
                      onClick={toggleMute}
                      title="Mute (M)"
                      aria-label={muted ? 'Unmute' : 'Mute'}
                    >
                      {muted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
                    </button>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={muted ? 0 : volume}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        const v = videoRef.current;
                        if (v) {
                          v.volume = val;
                          v.muted = val === 0;
                        }
                        setVolume(val);
                        setMuted(val === 0);
                      }}
                      className="cplayer__vol-slider"
                      aria-label="Volume"
                    />
                  </div>

                  <button
                    type="button"
                    className="cplayer__time"
                    onClick={() => setShowRemaining((r) => !r)}
                    title="Toggle remaining time"
                  >
                    <span>{formatTime(currentTime)}</span>
                    <span className="cplayer__time-sep">/</span>
                    <span>
                      {showRemaining && duration > currentTime
                        ? `-${formatTime(duration - currentTime)}`
                        : formatTime(duration)}
                    </span>
                  </button>
                </div>

                <div className="cplayer__controls-right">
                  {localSource && canLiveStream ? (
                    <button
                      type="button"
                      className={`cplayer__icon-btn cplayer__hide-xs${mode === 'local' ? ' is-active' : ''}`}
                      onClick={() => {
                        preservePosition();
                        setMode((m) => (m === 'local' ? 'live' : 'local'));
                      }}
                      title={mode === 'local' ? 'Playing Instant MP4' : 'Switch to Instant MP4'}
                      aria-label="Switch playback source"
                    >
                      {mode === 'local' ? <HardDrive size={15} /> : <Wifi size={15} />}
                    </button>
                  ) : null}

                  {/* Mini Speed Icon Button */}
                  <button
                    type="button"
                    className={`cplayer__mini-pill${openMenu === 'speed' || speed !== 1 ? ' is-active' : ''}`}
                    onClick={() => setOpenMenu((m) => (m === 'speed' ? null : 'speed'))}
                    title="Playback speed"
                    aria-label="Playback speed"
                  >
                    <Gauge size={14} />
                    <span>{speed}×</span>
                  </button>

                  {/* Mini Quality Icon Button (up to 4K) */}
                  <button
                    type="button"
                    className={`cplayer__mini-pill${openMenu === 'quality' ? ' is-active' : ''}`}
                    onClick={() => setOpenMenu((m) => (m === 'quality' ? null : 'quality'))}
                    title="Video quality (up to 4K)"
                    aria-label="Video quality"
                  >
                    <SlidersHorizontal size={14} />
                    <span>
                      {mode === 'local'
                        ? 'MP4'
                        : quality === 'auto'
                          ? resolvedQuality === '2160'
                            ? '4K'
                            : resolvedQuality
                              ? `${resolvedQuality}p`
                              : 'Auto'
                          : quality === '2160'
                            ? '4K'
                            : `${quality}p`}
                    </span>
                  </button>

                  <button
                    type="button"
                    className="cplayer__icon-btn cplayer__hide-xs"
                    onClick={() => void togglePiP()}
                    title="Picture-in-Picture"
                    aria-label="Picture in Picture"
                  >
                    <PictureInPicture2 size={15} />
                  </button>

                  <button
                    type="button"
                    className="cplayer__icon-btn"
                    onClick={() => void toggleFullscreen()}
                    title="Fullscreen (F)"
                    aria-label="Fullscreen"
                  >
                    {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
                  </button>
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
