import { useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { searchIdeas, type IdeaIndex } from '../lib/ideaMap';

/** Type part of an idea's name, or another word for it, and jump to it on the map. */
export function IdeaSearch({ index, unit, onPick }: { index: IdeaIndex; unit: string; onPick: (idea: number) => void }) {
  const [typed, setTyped] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const hits = searchIdeas(index, typed);
  const show = open && typed.trim() !== '';

  function pick(idea: number) {
    setTyped('');
    setOpen(false);
    input.current?.blur();
    onPick(idea);
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.stopPropagation(); setOpen(false); }
    if (!show || !hits.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      setActive(a => (a + (e.key === 'ArrowDown' ? 1 : hits.length - 1)) % hits.length);
    }
    if (e.key === 'Enter') pick(hits[active]);
  }

  return (
    <div className="imap-find" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <input ref={input} type="search" placeholder="Find an idea" autoComplete="off" value={typed}
        role="combobox" aria-label="Find an idea" aria-expanded={show} aria-controls="imap-hits"
        aria-activedescendant={show && hits.length ? `imap-hit-${active}` : undefined}
        onChange={e => { setTyped(e.target.value); setActive(0); setOpen(true); }} onFocus={() => setOpen(true)} onKeyDown={onKey} />
      {show && (
        <div className="imap-hits" id="imap-hits" role="listbox" aria-label="Ideas">
          {hits.map((i, n) => (
            <button key={i} id={`imap-hit-${n}`} role="option" aria-selected={n === active} tabIndex={-1} onClick={() => pick(i)}>
              {index.data.ideas[i].name}
              <small>{unit} {index.data.chapters[index.data.ideas[i].chapter].label}</small>
            </button>
          ))}
          {!hits.length && <p>No idea with that name. Try a shorter word.</p>}
        </div>
      )}
    </div>
  );
}
