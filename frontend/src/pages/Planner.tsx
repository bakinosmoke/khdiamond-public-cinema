import { useState } from 'react';
import { ClipboardList, Search } from 'lucide-react';
import { buildPlan } from '../api';
import PlanView from '../components/PlanView';
import { Alert, Spinner } from '../components/ui';
import type { DownloadPlan } from '../types';

export function Planner() {
  const [mode, setMode] = useState<'movies' | 'series'>('movies');
  const [seriesId, setSeriesId] = useState('');
  const [season, setSeason] = useState('');
  const [range, setRange] = useState('');
  const [grouping, setGrouping] = useState('');
  const [quality, setQuality] = useState('720');
  const [missingOnly, setMissingOnly] = useState(true);
  const [confirmedOnly, setConfirmedOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<DownloadPlan | null>(null);

  async function handleBuild(e: React.FormEvent) {
    e.preventDefault();
    if (mode === 'series' && !seriesId.trim()) return;
    setBusy(true);
    setError(null);
    setPlan(null);
    try {
      const parsedSeason = season.trim()
        ? Number.isNaN(Number(season.trim()))
          ? season.trim()
          : Number(season.trim())
        : undefined;
      const p = await buildPlan({
        mode,
        series_id: mode === 'series' ? seriesId.trim() : undefined,
        season: mode === 'series' ? parsedSeason : undefined,
        range: mode === 'series' && range.trim() ? range.trim() : undefined,
        grouping: mode === 'series' && grouping ? grouping : undefined,
        quality: quality.trim() || '720',
        missing_only: missingOnly,
        confirmed_only: confirmedOnly,
      });
      setPlan(p);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="page__header">
        <div>
          <h1 className="page__title">Planner</h1>
          <p className="page__sub">
            Build a selection plan before enqueueing. Review ready, already downloaded, duplicate,
            unavailable, and needs-reauth items.
          </p>
        </div>
      </div>

      {error ? <Alert kind="error">{error}</Alert> : null}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card__title">
          <ClipboardList size={16} /> Build download plan
        </div>
        <form className="form" onSubmit={handleBuild}>
          <div className="grid-3">
            <label className="field">
              <span className="field__label">Mode</span>
              <select
                className="input"
                value={mode}
                onChange={(e) => setMode(e.target.value as 'movies' | 'series')}
              >
                <option value="movies">Movies</option>
                <option value="series">TV Series / Anime</option>
              </select>
            </label>
            <label className="field">
              <span className="field__label">Quality</span>
              <select
                className="input"
                value={quality}
                onChange={(e) => setQuality(e.target.value)}
              >
                <option value="1080">1080p</option>
                <option value="720">720p</option>
                <option value="480">480p</option>
                <option value="360">360p</option>
              </select>
            </label>
            <div className="field">
              <span className="field__label">Filters</span>
              <label className="row" style={{ gap: 8 }}>
                <input
                  type="checkbox"
                  checked={missingOnly}
                  onChange={(e) => setMissingOnly(e.target.checked)}
                />
                <span>Missing only</span>
              </label>
              <label className="row" style={{ gap: 8 }}>
                <input
                  type="checkbox"
                  checked={confirmedOnly}
                  onChange={(e) => setConfirmedOnly(e.target.checked)}
                />
                <span>Confirmed access only</span>
              </label>
            </div>
          </div>

          {mode === 'series' ? (
            <>
              <label className="field">
                <span className="field__label">Series ID, slug, or URL</span>
                <input
                  className="input"
                  value={seriesId}
                  onChange={(e) => setSeriesId(e.target.value)}
                  placeholder="series media_id, slug, or https://khdiamond.net/tvshows/..."
                />
              </label>
              <div className="grid-3">
                <label className="field">
                  <span className="field__label">Season (optional)</span>
                  <input
                    className="input"
                    value={season}
                    onChange={(e) => setSeason(e.target.value)}
                    placeholder="all or 1"
                  />
                </label>
                <label className="field">
                  <span className="field__label">Episode range (optional)</span>
                  <input
                    className="input"
                    value={range}
                    onChange={(e) => setRange(e.target.value)}
                    placeholder="S01E01-S01E12"
                  />
                </label>
                <label className="field">
                  <span className="field__label">Grouping</span>
                  <select
                    className="input"
                    value={grouping}
                    onChange={(e) => setGrouping(e.target.value)}
                  >
                    <option value="">All</option>
                    <option value="season">Regular seasons</option>
                    <option value="special">Specials</option>
                    <option value="ova">OVAs</option>
                  </select>
                </label>
              </div>
            </>
          ) : null}

          <div className="form-actions">
            <button
              className="btn btn--primary"
              type="submit"
              disabled={busy || (mode === 'series' && !seriesId.trim())}
            >
              {busy ? <Spinner small /> : <Search size={16} />}
              Build plan
            </button>
          </div>
        </form>
      </div>

      {plan ? <PlanView plan={plan} /> : null}
    </div>
  );
}

export default Planner;
