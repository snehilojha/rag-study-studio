import type { Chapter, Topic } from '../types';

/** Every lesson in the book, chapter by chapter. */
export function BookContents({ chapters, topics, onOpen }: { chapters: Chapter[]; topics: Topic[]; onOpen: (topicId: number) => void }) {
  if (!topics.length) {
    return <p className="toc-none">This PDF’s table of contents has no sections, so there are no lessons to open.</p>;
  }
  return (
    <div className="toc">
      {chapters.map(chapter => {
        const own = topics.filter(t => t.chapter_id === chapter.id).sort((a, b) => a.order_index - b.order_index);
        return own.length > 0 && (
          <section key={chapter.id}>
            <h3>{chapter.title}</h3>
            {own.map(t => (
              <button key={t.id} onClick={() => onOpen(t.id)}><span>{t.title}</span><small>p. {t.page_label}</small></button>
            ))}
          </section>
        );
      })}
    </div>
  );
}
