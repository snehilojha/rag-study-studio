import { useEffect, useMemo, useRef } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useBookStore } from '../store/useBookStore';
import { indexIdeas, type Selection } from '../lib/ideaMap';
import { BookContents } from '../components/BookContents';
import { IdeaMap } from '../components/IdeaMap';
import { IdeaPanel } from '../components/IdeaPanel';
import { IdeaSearch } from '../components/IdeaSearch';
import { MapStatus } from '../components/MapStatus';
import { ErrorNote } from '../components/ui';
import type { IdeaMapData } from '../types';

const CHECK_EVERY_MS = 4000;

export function BookMap() {
  const { bookId } = useParams<{ bookId: string }>();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const id = Number(bookId);

  const {
    books, booksLoaded, selectedBook, chapters, allTopics, ideaMap, mapError, isLoading, error,
    fetchBooks, selectBook, fetchIdeaMap, buildIdeaMap,
  } = useBookStore();
  const book = books.find(b => b.id === id) ?? null;
  const missing = booksLoaded && !book;
  const ready = !isLoading && !error && book !== null && selectedBook?.id === id;

  useEffect(() => { if (books.length === 0) fetchBooks(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // After a refresh the book only arrives once the library has loaded, so wait for it.
  useEffect(() => { if (book) selectBook(book); }, [book?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const reading = ready && ideaMap?.status === 'reading';
  useEffect(() => {
    if (!reading) return;
    const timer = setInterval(() => fetchIdeaMap(id), CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [reading, id]); // eslint-disable-line react-hooks/exhaustive-deps

  const data = ready ? ideaMap?.map ?? null : null;
  const index = useMemo(() => (data ? indexIdeas(data) : null), [data]);
  const showMap = index !== null && params.get('view') !== 'contents';
  const unit = book?.structure_source === 'flat' ? 'part' : 'chapter';

  // The pick lives in the address, so Back works and a link can open the map at a chapter.
  const selection = useMemo(() => readSelection(params, data), [params, data]);
  function select(next: Selection) {
    if (JSON.stringify(next) === JSON.stringify(selection)) return;
    setParams(next.kind === 'idea' ? { idea: String(next.idea) } : next.kind === 'chapter' ? { chapter: String(next.chapter + 1) } : {});
  }

  useEffect(() => {
    if (!showMap) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') select({ kind: 'all' }); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const panel = useRef<HTMLElement>(null);
  useEffect(() => { panel.current?.scrollTo(0, 0); }, [selection]);
  function selectFromPanel(next: Selection) {
    select(next);
    // On a narrow screen the panel sits below the map, so stay at its top.
    if (window.innerWidth <= 980) panel.current?.scrollIntoView();
  }

  const openLesson = (topicId: number) => navigate(`/books/${id}/topics/${topicId}`);
  const message = missing ? 'This book isn’t in your library.' : 'Loading…';

  return (
    <div className="bookpage">
      <header>
        <button className="back" onClick={() => navigate('/')}>
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true"><path d="M8 2L4 6l4 4" /></svg>
          Library
        </button>
        <h1>{book?.title ?? (missing ? 'Book not found' : 'Book')}</h1>
        {index && (
          <nav aria-label="View">
            <button aria-pressed={showMap} onClick={() => setParams({})}>Idea map</button>
            <button aria-pressed={!showMap} onClick={() => setParams({ view: 'contents' })}>Contents</button>
          </nav>
        )}
        {index && showMap && <IdeaSearch index={index} unit={unit} onPick={idea => select({ kind: 'idea', idea })} />}
      </header>

      {!ready ? (
        <main className="middle">
          {error ? <div style={{ maxWidth: 460 }}><ErrorNote message={error} onRetry={() => (book ? selectBook(book) : fetchBooks())} /></div> : <p>{message}</p>}
        </main>
      ) : index && showMap ? (
        <main className="imap">
          <IdeaMap index={index} unit={unit} selection={selection} onSelect={select} />
          <aside className="imap-panel" ref={panel}>
            <IdeaPanel index={index} unit={unit} selection={selection} topics={allTopics} onSelect={selectFromPanel} onOpenLesson={openLesson} />
          </aside>
        </main>
      ) : (
        <main className="lessons">
          {ideaMap && !index && <MapStatus state={ideaMap} unit={unit} error={mapError} onBuild={() => buildIdeaMap(id)} />}
          <h2>Lessons</h2>
          <BookContents chapters={chapters} topics={allTopics} onOpen={openLesson} />
        </main>
      )}
    </div>
  );
}

/** ?idea=12, ?chapter=18, or ?page=231 to open the chapter that page is in. Anything else is the whole map. */
function readSelection(params: URLSearchParams, data: IdeaMapData | null): Selection {
  const read = (key: string) => (params.has(key) ? Number(params.get(key)) : NaN);
  if (data) {
    const idea = read('idea');
    if (data.ideas[idea]) return { kind: 'idea', idea };
    const page = read('page');
    const chapter = Number.isNaN(page) ? read('chapter') - 1 : data.chapters.findIndex(c => c.start_page <= page && page <= c.end_page);
    if (data.chapters[chapter]) return { kind: 'chapter', chapter };
  }
  return { kind: 'all' };
}
