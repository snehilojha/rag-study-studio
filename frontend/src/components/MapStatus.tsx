import { ErrorNote } from './ui';
import type { IdeaMapState } from '../types';

/** Shown while a book has no finished map: start the read, watch it, or carry on. */
export function MapStatus({ state, unit, error, onBuild }: { state: IdeaMapState; unit: string; error: string | null; onBuild: () => void }) {
  const { status, done, total } = state;
  return (
    <section className="imap-card" aria-live="polite">
      <h2>Idea map</h2>
      {status === 'none' && (
        <>
          <p>See how this book’s ideas build on each other, from the first {unit} to the last.</p>
          <p className="soft">
            An AI reads the whole book once, in the background. A 300-page book takes about 15 minutes and costs around 10 cents.
            The map is saved, so after that it opens right away.
          </p>
          <button className="imap-go" onClick={onBuild}>Build the map</button>
        </>
      )}
      {status === 'reading' && (
        <>
          <p>{state.reading ? `Reading ${unit} ${done + 1} of ${total}: ${state.reading}` : 'Putting the map together'}</p>
          <div className="imap-bar" role="progressbar" aria-label="Book read so far" aria-valuemin={0} aria-valuemax={total} aria-valuenow={done}>
            <span style={{ width: `${(done / total) * 100}%` }} />
          </div>
          <p className="soft">{state.ideas_found} ideas found so far. You can keep studying. The map opens here when it’s done.</p>
        </>
      )}
      {status === 'stopped' && (
        <>
          <p>Stopped after {done} of {total} {unit}s. What it read is saved, so it carries on from there.</p>
          {state.error && <p className="soft">{state.error}</p>}
          <button className="imap-go" onClick={onBuild}>Carry on</button>
        </>
      )}
      {error && <div style={{ marginTop: 16 }}><ErrorNote message={error} /></div>}
    </section>
  );
}
