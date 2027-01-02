import { useCallback, useEffect, useRef, useState } from 'react';
import { Film, Tv } from 'lucide-react';
import { artworkProxyUrl, isProxyableArtworkHost, mediaArtworkUrl } from '../api';

export interface PosterImageProps {
  src: string | null | undefined;
  alt: string;
  mediaId?: string | null;
  artworkKind?: 'poster' | 'backdrop';
  seed?: string;
  title?: string | null;
  year?: number | string | null;
  isSeries?: boolean;
  aspect?: 'poster' | 'landscape';
  width?: number;
  eager?: boolean;
  compact?: boolean;
  hideFallbackIcon?: boolean;
  className?: string;
}

function hashSeed(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

/**
 * Crisp, anonymous cinema poster & backdrop component.
 * 1. Uses opaque `/api/v1/artwork/media/{mediaId}/poster?w=480` when `mediaId` is provided
 *    so upstream CDN domains never appear in browser DOM or Network logs.
 * 2. Renders razor-sharp HiDPI WebP (`w=480` cards, `w=640` detail/landscape) with clean
 *    edge-to-edge `object-fit: cover` (ZERO blur filters on posters!).
 * 3. Never flashes stale art on slide changes; shows a jewel-toned typographic card only
 *    if artwork is absent or unreachable.
 */
export default function PosterImage({
  src,
  alt,
  mediaId,
  artworkKind = 'poster',
  seed,
  title,
  year,
  isSeries = false,
  aspect = 'poster',
  width,
  eager = false,
  compact = false,
  hideFallbackIcon = false,
  className = '',
}: PosterImageProps) {
  const cleanedSrc = (src ?? '').trim();
  const cleanMediaId = (mediaId ?? '').trim();
  const canOpaque = Boolean(cleanMediaId && cleanedSrc);
  const canProxy = Boolean(cleanedSrc) && isProxyableArtworkHost(cleanedSrc);
  const targetWidth =
    width ?? (aspect === 'landscape' ? 640 : compact ? 240 : 480);

  const imgRef = useRef<HTMLImageElement | null>(null);
  const [stage, setStage] = useState<'opaque' | 'proxy' | 'direct' | 'fallback'>(() => {
    if (!cleanedSrc) return 'fallback';
    if (canOpaque) return 'opaque';
    return canProxy ? 'proxy' : 'direct';
  });
  const [loadedUrl, setLoadedUrl] = useState<string>('');

  const identityKey = `${cleanMediaId}|${artworkKind}|${cleanedSrc}`;
  const [prevKey, setPrevKey] = useState(identityKey);
  if (prevKey !== identityKey) {
    setPrevKey(identityKey);
    const nextStage = !cleanedSrc
      ? 'fallback'
      : canOpaque
        ? 'opaque'
        : canProxy
          ? 'proxy'
          : 'direct';
    setStage(nextStage);
  }

  const activeUrl =
    stage === 'opaque'
      ? mediaArtworkUrl(cleanMediaId, artworkKind, targetWidth)
      : stage === 'proxy'
        ? artworkProxyUrl(cleanedSrc, targetWidth)
        : stage === 'direct'
          ? cleanedSrc
          : '';

  const isLoaded = Boolean(activeUrl && loadedUrl === activeUrl);

  const setImgNode = useCallback(
    (node: HTMLImageElement | null) => {
      imgRef.current = node;
      if (node && node.complete && node.naturalWidth > 0 && activeUrl) {
        setLoadedUrl(activeUrl);
      }
    },
    [activeUrl],
  );

  useEffect(() => {
    if (!activeUrl || isLoaded) return;
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) {
      setLoadedUrl(activeUrl);
      return;
    }
    if (stage === 'opaque' || stage === 'proxy') {
      const watchdog = window.setTimeout(() => {
        const cur = imgRef.current;
        if (!cur || !cur.complete || cur.naturalWidth === 0) {
          setStage(stage === 'opaque' && canProxy ? 'proxy' : 'direct');
        }
      }, 9000);
      return () => window.clearTimeout(watchdog);
    }
    return undefined;
  }, [activeUrl, isLoaded, stage, canProxy]);

  const paletteIdx = hashSeed(seed || cleanMediaId || title || alt || 'khdiamond') % 6;
  const label = (title || alt || 'Cinema').trim();

  const fallbackFace = (
    <div
      className={`pfall pfall--p${paletteIdx} pfall--${aspect}${
        compact ? ' pfall--compact' : ''
      }`}
      aria-hidden={stage !== 'fallback' && Boolean(cleanedSrc)}
    >
      {!hideFallbackIcon ? (
        <div className="pfall__icon" aria-hidden="true">
          {isSeries ? <Tv size={compact ? 20 : 28} /> : <Film size={compact ? 20 : 28} />}
        </div>
      ) : null}
      {!compact ? (
        <div className="pfall__copy">
          <span className="pfall__title">{label}</span>
          {year ? <span className="pfall__year">{year}</span> : null}
        </div>
      ) : null}
    </div>
  );

  if (stage === 'fallback' || !cleanedSrc) {
    return (
      <div
        className={`pimg-wrap pimg-wrap--p${paletteIdx}${className ? ` ${className}` : ''}`}
        role="img"
        aria-label={alt}
      >
        {fallbackFace}
      </div>
    );
  }

  return (
    <div
      className={`pimg-wrap pimg-wrap--p${paletteIdx}${
        isLoaded ? ' is-loaded' : ' is-loading'
      }${className ? ` ${className}` : ''}`}
    >
      {!isLoaded ? fallbackFace : null}
      <img
        key={activeUrl}
        ref={setImgNode}
        src={activeUrl}
        alt={alt}
        loading={eager ? 'eager' : 'lazy'}
        decoding="async"
        referrerPolicy="no-referrer"
        className="pimg"
        onLoad={() => setLoadedUrl(activeUrl)}
        onError={() => {
          if (stage === 'opaque' && canProxy) {
            setStage('proxy');
          } else if (stage === 'opaque' || stage === 'proxy') {
            setStage('direct');
          } else {
            setStage('fallback');
          }
        }}
      />
    </div>
  );
}
