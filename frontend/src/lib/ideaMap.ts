// The idea map without any drawing: who links to whom, what to search for,
// and where names fit between the dots.

import type { IdeaMapData, IdeaLink } from '../types';

export type Selection =
  | { kind: 'all' }
  | { kind: 'idea'; idea: number }
  | { kind: 'chapter'; chapter: number };

/** An idea as drawn: 'me' is the picked one, 'from' comes before it, 'to' uses it. */
export type Role = 'me' | 'big' | 'from' | 'to' | 'unstated';

export interface IdeaIndex {
  data: IdeaMapData;
  before: IdeaLink[][];    // links into each idea, stated in the book
  after: IdeaLink[][];     // links out of each idea, stated in the book
  unstated: IdeaLink[][];  // links in either direction that the book never states
  later: number[][];       // the later chapters each idea comes back in
  radius: number[];
}

export function indexIdeas(data: IdeaMapData): IdeaIndex {
  const { ideas, links } = data;
  const lists = () => ideas.map((): IdeaLink[] => []);
  const before = lists(), after = lists(), unstated = lists();
  for (const link of links) {
    if (link.stated) {
      after[link.source].push(link);
      before[link.target].push(link);
    } else {
      unstated[link.source].push(link);
      unstated[link.target].push(link);
    }
  }
  const byBook = (end: 'source' | 'target') => (a: IdeaLink, b: IdeaLink) =>
    ideas[a[end]].chapter - ideas[b[end]].chapter || a[end] - b[end];
  before.forEach(l => l.sort(byBook('source')));
  after.forEach(l => l.sort(byBook('target')));
  const later = ideas.map((idea, i) =>
    [...new Set(after[i].map(l => ideas[l.target].chapter))].filter(c => c > idea.chapter).sort((a, b) => a - b));
  return { data, before, after, unstated, later, radius: later.map(l => 3.2 + 1.9 * Math.sqrt(l.length)) };
}

/** What a selection lights up: a role for each idea involved, and the links to draw over the rest. */
export function highlight(ix: IdeaIndex, sel: Selection) {
  const { ideas } = ix.data;
  const roles = new Map<number, Role>();
  const lines: { link: IdeaLink; role: 'from' | 'to' | 'unstated' }[] = [];
  if (sel.kind === 'idea') {
    for (const link of ix.before[sel.idea]) { roles.set(link.source, 'from'); lines.push({ link, role: 'from' }); }
    for (const link of ix.after[sel.idea]) { roles.set(link.target, 'to'); lines.push({ link, role: 'to' }); }
    for (const link of ix.unstated[sel.idea]) {
      const other = link.source === sel.idea ? link.target : link.source;
      if (!roles.has(other)) roles.set(other, 'unstated');
      lines.push({ link, role: 'unstated' });
    }
    roles.set(sel.idea, 'me');
  }
  if (sel.kind === 'chapter') {
    ideas.forEach((idea, i) => {
      if (idea.chapter !== sel.chapter) return;
      roles.set(i, 'big');
      for (const link of ix.before[i]) {
        if (ideas[link.source].chapter < sel.chapter) { roles.set(link.source, 'from'); lines.push({ link, role: 'from' }); }
      }
    });
  }
  return { roles, lines };
}

/** Ideas that match what was typed, best match first. */
export function searchIdeas(ix: IdeaIndex, typed: string): number[] {
  // So "minimising" finds "Minimizing" and "neighbours" finds "neighbors".
  const plain = (s: string) => s.toLowerCase().replace(/z/g, 's').replace(/our/g, 'or');
  const text = plain(typed.trim());
  if (!text) return [];
  const rank = (i: number) => {
    const name = plain(ix.data.ideas[i].name), also = ix.data.ideas[i].also.map(plain);
    if (name.startsWith(text)) return 0;
    if (name.includes(text)) return 1;
    if (also.some(a => a.startsWith(text))) return 2;
    return also.some(a => a.includes(text)) ? 3 : 9;
  };
  return ix.data.ideas.map((_, i) => [i, rank(i)]).filter(([, r]) => r < 9)
    .sort((a, b) => a[1] - b[1] || ix.later[b[0]].length - ix.later[a[0]].length)
    .slice(0, 7).map(([i]) => i);
}

// ---------------------------------------------------------------------------
// Names on the map
// ---------------------------------------------------------------------------

export interface Label {
  idea: number;
  role: Role | '';
  lines: string[];
  x: number;        // where the text is anchored
  top: number;
  size: number;
  anchor: 'start' | 'middle' | 'end';
  lead: [number, number, number, number] | null;  // a thin line back to the dot, when the name sits far from it
}

type Box = [number, number, number, number];
const touches = (a: Box, b: Box) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
let pen: CanvasRenderingContext2D | null = null;

/** Break a long name into two lines, near its middle. */
function twoLines(name: string): string[] {
  const spaces = [...name.matchAll(/ /g)].map(m => m.index!);
  if (name.length < 16 || !spaces.length) return [name];
  const at = spaces.reduce((best, i) => (Math.abs(i - name.length / 2) < Math.abs(best - name.length / 2) ? i : best));
  return [name.slice(0, at), name.slice(at + 1)];
}

const SMALL_MAP = 40;  // with this few ideas there's room to name them all

/** Which ideas get a name when nothing is picked: the ones that come back most, and one per chapter. */
function namedOnWholeMap(ix: IdeaIndex): [number, Role | ''][] {
  const { ideas, chapters } = ix.data;
  const busy = (i: number) => ix.before[i].length + ix.after[i].length;
  const main = ideas.map((_, i) => i).filter(i => ix.later[i].length > 1).sort((a, b) => ix.later[b].length - ix.later[a].length);
  const extra = chapters.flatMap((_, c) => {
    const mine = ideas.map((_, i) => i).filter(i => ideas[i].chapter === c);
    return mine.length && !mine.some(i => ix.later[i].length > 1) ? [mine.reduce((a, b) => (busy(b) > busy(a) ? b : a))] : [];
  });
  main.splice(14, 0, ...extra);
  if (ideas.length <= SMALL_MAP) main.push(...ideas.map((_, i) => i).filter(i => !main.includes(i)));
  return main.map(i => [i, ix.later[i].length > 3 ? 'big' : '']);
}

/** Place names so none covers another name or a lit dot. A name with no free spot is left out. */
export function placeLabels(ix: IdeaIndex, sel: Selection, roles: Map<number, Role>, at: (i: number) => [number, number], width: number, height: number): Label[] {
  const { ideas } = ix.data;
  const order: Record<string, number> = { me: 0, big: 1, from: 2, to: 2, unstated: 3 };
  const wanted: [number, Role | ''][] = sel.kind === 'all'
    ? namedOnWholeMap(ix)
    : [...roles].sort((a, b) => order[a[1]] - order[b[1]] || ix.later[b[0]].length - ix.later[a[0]].length);
  const lit = sel.kind === 'all' ? ideas.map((_, i) => i).filter(i => ix.later[i].length) : [...roles.keys()];
  const dots = lit.map(i => { const [x, y] = at(i), r = ix.radius[i] + 1; return { i, box: [x - r, y - r, x + r, y + r] as Box }; });

  pen ??= document.createElement('canvas').getContext('2d')!;
  const taken: Box[] = [], labels: Label[] = [];
  for (const [i, role] of wanted) {
    const me = role === 'me', size = me ? 17 : role === 'big' ? 14 : 13;
    pen.font = `${me ? 700 : role === 'big' ? 600 : 500} ${size}px "DM Sans", sans-serif`;
    const lines = me ? [ideas[i].name] : twoLines(ideas[i].name);
    const w = Math.max(...lines.map(l => pen!.measureText(l).width)) + 4, h = lines.length * (size + 2);
    const [x, y] = at(i), gap = ix.radius[i] + (me ? 9 : 5);

    const above: [number, number, Label['anchor']] = [x - w / 2, y - gap - h, 'middle'];
    const below: [number, number, Label['anchor']] = [x - w / 2, y + gap, 'middle'];
    const beside = [0, 18, -18, 34, -34, 52, -52, 72, -72].flatMap((o): [number, number, Label['anchor']][] =>
      [[x + gap, y - h / 2 + o, 'start'], [x - gap - w, y - h / 2 + o, 'end']]);
    const spots = me ? [above, below, ...beside] : [...beside.slice(0, 2), above, below, ...beside.slice(2)];

    for (const [left, top, anchor] of spots) {
      const box: Box = [left - 2, top - 1, left + w + 2, top + h + 1];
      if (box[0] < 2 || box[2] > width - 2 || box[1] < 2 || box[3] > height - 2) continue;
      if (taken.some(t => touches(t, box)) || dots.some(d => d.i !== i && touches(d.box, box))) continue;
      taken.push(box);
      const middle = top + h / 2;
      labels.push({
        idea: i, role, lines, top, size, anchor,
        x: anchor === 'start' ? left : anchor === 'end' ? left + w : left + w / 2,
        lead: Math.abs(middle - y) > 30 && anchor !== 'middle' ? [x, y, anchor === 'start' ? left - 2 : left + w + 2, middle] : null,
      });
      break;
    }
  }
  return labels;
}
