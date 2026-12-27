import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent, PointerEvent } from 'react';
import { highlight, placeLabels, type IdeaIndex, type Selection } from '../lib/ideaMap';
import type { IdeaLink } from '../types';
import './ideaMap.css';

interface Props {
  index: IdeaIndex;
  unit: string;  // "chapter", or "part" for a book with no outline
  selection: Selection;
  onSelect: (selection: Selection) => void;
}

/** Ideas from left to right in the order of the book, with a curve from each to where it's used. */
export function IdeaMap({ index, unit, selection, onSelect }: Props) {
  const { chapters, ideas, links } = index.data;
  const scroller = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [fontLoads, setFontLoads] = useState(0);
  const [tip, setTip] = useState<{ text: string; x: number; y: number } | null>(null);

  useEffect(() => {
    const watcher = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }));
    if (box.current) watcher.observe(box.current);
    // Names are placed by their width, so place them again once the real font arrives.
    const fontLoaded = () => setFontLoads(n => n + 1);
    document.fonts.addEventListener('loadingdone', fontLoaded);
    return () => { watcher.disconnect(); document.fonts.removeEventListener('loadingdone', fontLoaded); };
  }, []);

  const { w, h } = size;
  const step = w / chapters.length;
  const at = useMemo(() => (i: number): [number, number] => [ideas[i].x * w, 26 + ideas[i].y * (h - 56)], [ideas, w, h]);
  const { roles, lines } = useMemo(() => highlight(index, selection), [index, selection]);
  const labels = useMemo(
    () => (w > 0 ? placeLabels(index, selection, roles, at, w, h) : []),
    [index, selection, roles, at, w, h, fontLoads], // eslint-disable-line react-hooks/exhaustive-deps
  );

  function curve({ source, target }: IdeaLink) {
    const [x1, y1] = at(source), [x2, y2] = at(target);
    const bend = Math.max(14, (x2 - x1) / 2);
    return `M${x1} ${y1}C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`;
  }

  // On a narrow screen the map is wider than the page, so bring the pick into view.
  useEffect(() => {
    setTip(null);
    const el = scroller.current;
    if (!el || el.scrollWidth <= el.clientWidth || selection.kind === 'all') return;
    const x = selection.kind === 'idea' ? at(selection.idea)[0] : (selection.chapter + 0.5) * step;
    el.scrollTo({ left: x - el.clientWidth / 2, behavior: 'smooth' });
  }, [selection]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The dot closest to the pointer, if any is close. Small dots would be hard to hit exactly. */
  function nearest(e: MouseEvent): number | null {
    const r = box.current!.getBoundingClientRect();
    let best: number | null = null, reach = 24;
    ideas.forEach((_, i) => {
      const [x, y] = at(i);
      const d = Math.hypot(x - (e.clientX - r.left), y - (e.clientY - r.top)) - index.radius[i] * 0.6;
      if (d < reach) { reach = d; best = i; }
    });
    return best;
  }

  function hover(e: PointerEvent) {
    if (e.pointerType !== 'mouse') return;
    const i = nearest(e);
    if (i === null) return setTip(null);
    const [x, y] = at(i);
    setTip({ text: `${ideas[i].name}, ${unit} ${chapters[ideas[i].chapter].label}`, x, y: y - index.radius[i] });
  }

  // The number strip shows which chapters the lit lines reach.
  const picked = selection.kind === 'chapter' ? selection.chapter : selection.kind === 'idea' ? ideas[selection.idea].chapter : -1;
  const uses = new Set(lines.filter(l => l.role === 'from').map(l => ideas[l.link.source].chapter));
  const usedIn = new Set(lines.filter(l => l.role === 'to').map(l => ideas[l.link.target].chapter));
  const selectionKey = JSON.stringify(selection);  // restarts the line animation on a new pick

  return (
    <div className="imap-scroll" ref={scroller}>
      <div className="imap-wide" style={{ minWidth: chapters.length * 36 }}>
        <p className="imap-ask" id="imap-ask">Pick the {unit} you’re reading, or any dot.</p>
        <div className="imap-rail" role="group" aria-labelledby="imap-ask"
          style={{ gridTemplateColumns: `repeat(${chapters.length}, minmax(0, 1fr))` }} onPointerLeave={() => setTip(null)}>
          {chapters.map((chapter, c) => (
            <button key={c} aria-label={`${unit} ${chapter.label}, ${chapter.title}`} aria-pressed={selection.kind === 'chapter' && c === picked}
              className={c === picked ? 'on' : uses.has(c) ? 'from' : usedIn.has(c) ? 'to' : ''}
              onClick={() => onSelect({ kind: 'chapter', chapter: c })}
              onPointerEnter={e => e.pointerType === 'mouse' && setTip({ text: chapter.title, x: (c + 0.5) * step, y: -10 })}>
              {chapter.label}
            </button>
          ))}
        </div>

        <div className="imap-box" ref={box}>
          {w > 0 && (
            <svg className={selection.kind === 'all' ? '' : 'dim'} role="img"
              aria-label={`Map of the book’s ideas, from the first ${unit} on the left to the last on the right. The panel lists the same links as text.`}
              onPointerMove={hover} onPointerLeave={() => setTip(null)}
              onClick={e => { const i = nearest(e); onSelect(i === null ? { kind: 'all' } : { kind: 'idea', idea: i }); }}>
              {chapters.map((_, c) => {
                const here = selection.kind === 'chapter' && c === picked;
                return (c % 2 === 1 || here) && <rect key={c} className={here ? 'here' : 'band'} x={c * step} y={0} width={step} height={h} />;
              })}
              <g className="web">{links.filter(l => l.stated).map(l => <path key={`${l.source}-${l.target}`} d={curve(l)} />)}</g>
              <g className="lit" key={selectionKey}>
                {lines.map(({ link, role }) => (
                  <path key={`${link.source}-${link.target}`} className={role} d={curve(link)} pathLength={role === 'unstated' ? undefined : 1} />
                ))}
              </g>
              {ideas.map((_, i) => {
                const [x, y] = at(i), role = roles.get(i);
                return <circle key={i} cx={x} cy={y} r={role ? Math.max(index.radius[i], 5) : index.radius[i]}
                  className={`dot ${role ? `k ${role}` : index.later[i].length ? '' : 'small'}`} />;
              })}
              {selection.kind === 'idea' && (
                <circle className="halo" cx={at(selection.idea)[0]} cy={at(selection.idea)[1]} r={index.radius[selection.idea] + 5} />
              )}
              {labels.map(l => (
                <g key={l.idea}>
                  {l.lead && <path className="lead" d={`M${l.lead[0]} ${l.lead[1]}L${l.lead[2]} ${l.lead[3]}`} />}
                  <text className={l.role} textAnchor={l.anchor}>
                    {l.lines.map((line, n) => <tspan key={n} x={l.x} y={l.top + l.size * 0.86 + n * (l.size + 2)}>{line}</tspan>)}
                  </text>
                </g>
              ))}
            </svg>
          )}
          {tip && <Tip {...tip} width={w} />}
        </div>
      </div>
    </div>
  );
}

/** A small name tag above a point, kept inside the map. */
function Tip({ text, x, y, width }: { text: string; x: number; y: number; width: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [spot, setSpot] = useState<{ left: number; top: number } | null>(null);
  useEffect(() => {
    const el = ref.current!;
    const top = y - el.offsetHeight - 14;
    setSpot({ left: Math.max(4, Math.min(width - el.offsetWidth - 4, x - el.offsetWidth / 2)), top: top < 0 ? y + 16 : top });
  }, [text, x, y, width]);
  return <div className="imap-tip" ref={ref} style={spot ?? { visibility: 'hidden' }}>{text}</div>;
}
