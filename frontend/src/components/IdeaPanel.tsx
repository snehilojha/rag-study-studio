import { useState } from 'react';
import type { ReactNode } from 'react';
import type { IdeaIndex, Selection } from '../lib/ideaMap';
import type { IdeaLink, Topic } from '../types';

interface Props {
  index: IdeaIndex;
  unit: string;
  selection: Selection;
  topics: Topic[];
  onSelect: (selection: Selection) => void;
  onOpenLesson: (topicId: number) => void;
}

const listed = (items: string[]) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);
const plural = (n: number, word: string) => (n === 1 ? word : `${word}s`);

/** The map's selection as text: what it builds on, and where it's used. */
export function IdeaPanel({ index, unit, selection, topics, onSelect, onOpenLesson }: Props) {
  const { chapters, ideas } = index.data;
  const [quotes, setQuotes] = useState(false);

  const comesBack = (i: number) => `Used again in ${plural(index.later[i].length, unit)} ${listed(index.later[i].map(c => chapters[c].label))}`;

  /** One idea in a list. `page` is where it's taught, unless the row is about a link. */
  const row = (idea: number, details: ReactNode, page = ideas[idea].page_label) => (
    <button key={idea} className="imap-row" onClick={() => onSelect({ kind: 'idea', idea })}>
      <i>{chapters[ideas[idea].chapter].label}</i>
      <b>{ideas[idea].name}</b>
      <small>{page && `p. ${page}`}</small>
      {details}
    </button>
  );

  const linkRow = (link: IdeaLink, idea: number) => row(idea, (
    <>
      {link.how && <span>{link.how}.</span>}
      {quotes && link.quote && <q>{link.quote}</q>}
    </>
  ), link.page_label);

  const quoteSwitch = (
    <label className="imap-check">
      <input type="checkbox" checked={quotes} onChange={e => setQuotes(e.target.checked)} />
      Show the book’s own sentences
    </label>
  );

  let body: ReactNode;
  if (selection.kind === 'idea') {
    const i = selection.idea, idea = ideas[i], chapter = chapters[idea.chapter];
    const before = index.before[i], after = index.after[i], unstated = index.unstated[i];
    const lesson = topics.find(t => t.id === idea.topic_id);
    body = (
      <>
        <p className="imap-where">Taught in {unit} {chapter.label}, {chapter.title}, p. {idea.page_label}</p>
        <h2>{idea.name}</h2>
        <p className="imap-what">{idea.what}</p>
        {lesson && <button className="imap-open" onClick={() => onOpenLesson(lesson.id)}>Open the lesson<span>{lesson.title}</span></button>}
        {before.length + after.length > 0 && quoteSwitch}
        {before.length > 0 && <Group title="Builds on" tone="from">{before.map(l => linkRow(l, l.source))}</Group>}
        {after.length > 0 && <Group title="Used in" tone="to">{after.map(l => linkRow(l, l.target))}</Group>}
        {unstated.length > 0 && (
          <Group title="Also connected" tone="unstated" note="The book doesn’t say this directly.">
            {unstated.map(l => linkRow(l, l.source === i ? l.target : l.source))}
          </Group>
        )}
        {before.length + after.length + unstated.length === 0 && <p className="imap-none">Nothing else in the book is linked to this idea.</p>}
      </>
    );
  } else if (selection.kind === 'chapter') {
    const c = selection.chapter;
    const own = ideas.map((_, i) => i).filter(i => ideas[i].chapter === c);
    const needs = new Map<number, IdeaLink[]>();
    for (const i of own) {
      for (const link of index.before[i]) {
        if (ideas[link.source].chapter < c) needs.set(link.source, [...(needs.get(link.source) ?? []), link]);
      }
    }
    body = (
      <>
        <p className="imap-where">You’re reading {unit} {chapters[c].label}</p>
        <h2>{chapters[c].title}</h2>
        <p className="imap-what">
          {needs.size ? `It uses ${needs.size} ${plural(needs.size, 'idea')} from earlier ${unit}s.` : `It doesn’t need anything from earlier ${unit}s.`}
        </p>
        {needs.size > 0 && quoteSwitch}
        {needs.size > 0 && (
          <Group title="What you need from before" tone="from">
            {[...needs].sort(([a], [b]) => ideas[a].chapter - ideas[b].chapter || a - b).map(([source, links]) => row(source, (
              <>
                <span className="soft">{ideas[source].what}</span>
                {links.map(l => (
                  <span key={l.target}>
                    <b>{ideas[l.target].name}:</b> {l.how}.
                    {quotes && l.quote && <q>{l.quote}</q>}
                  </span>
                ))}
              </>
            )))}
          </Group>
        )}
        {own.length > 0 && (
          <Group title={`New in this ${unit}`}>
            {own.map(i => row(i, index.later[i].length > 0 && <span className="soft">{comesBack(i)}</span>))}
          </Group>
        )}
      </>
    );
  } else {
    const most = ideas.map((_, i) => i).filter(i => index.later[i].length).sort((a, b) => index.later[b].length - index.later[a].length).slice(0, 10);
    body = (
      <>
        <h2>How the book’s ideas connect</h2>
        <p className="imap-what">Each dot is an idea. A line runs from where it’s taught to where it’s used. Bigger dots come back in more {unit}s.</p>
        {most.length > 0 && (
          <Group title="Ideas that come back most">
            {most.map(i => row(i, <span className="soft">{comesBack(i)}</span>))}
          </Group>
        )}
      </>
    );
  }

  return (
    <>
      {selection.kind !== 'all' && <button className="imap-back" onClick={() => onSelect({ kind: 'all' })}>Show the whole map</button>}
      <div aria-live="polite">{body}</div>
      <p className="imap-note">An AI found these links by reading the book, so a few may be wrong.</p>
    </>
  );
}

function Group({ title, tone = '', note, children }: { title: string; tone?: string; note?: string; children: ReactNode }) {
  return (
    <section className={`imap-group ${tone}`}>
      <h3>{title}</h3>
      {note && <p>{note}</p>}
      {children}
    </section>
  );
}
