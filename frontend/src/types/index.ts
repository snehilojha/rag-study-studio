// Shared frontend types — mirrors backend models.py shapes returned by FastAPI.

/** Processing state of a book through the ingestion pipeline. */
export type BookStatus = "pending" | "processing" | "ready" | "failed";

/** A book uploaded by the user. Returned by GET /books and POST /books. */
export interface Book {
  id: number;
  title: string;
  author: string;
  uploaded_at: string;
  status: BookStatus;
  structure_source: "toc" | "flat"; // "flat" when the PDF has no usable table of contents
}

/** A chapter extracted from a book's PDF. Returned by GET /chapters/{book_id}. */
export interface Chapter {
  id: number;
  book_id: number;
  title: string;
  order_index: number;
  start_page: number;
  end_page: number;
  summary: string | null;
}

/** A topic extracted from a chapter, enriched with chapter metadata.
 *  Returned by GET /topics/book/{book_id}. Used to build the concept graph. */
export interface Topic {
  id: number;
  title: string;
  order_index: number;
  start_page: number;
  end_page: number;
  page_label: string; // number printed on the start page
  summary: string | null;
  chapter_id: number;
  chapter_title: string;
  chapter_order_index: number;
}

/** Edge type values matching backend EdgeType enum. */
export type EdgeType = "prerequisite" | "extension" | "application" | "contrast";

/** A connection entry as returned by GET /study/connections/{topic_id}.
 *  Includes the LLM-generated reason and relationship label. */
export interface TopicConnection {
  source_topic: string;
  source_topic_id: number;
  target_topic: string;
  target_topic_id: number;
  relationship: EdgeType;
  valid: boolean;
  reason: string;
}

// ---------------------------------------------------------------------------
// Idea map types — returned by GET and POST /map/{book_id}
// ---------------------------------------------------------------------------

export interface IdeaChapter {
  label: string;       // the book's own number, like "8"
  title: string;
  start_page: number;  // positions in the PDF file
  end_page: number;
}

export interface Idea {
  name: string;
  also: string[];      // other names, used by the search
  what: string;
  chapter: number;     // position in IdeaMapData.chapters
  page_label: string;  // number printed on the page that first explains it
  topic_id: number | null;  // the lesson that covers it
  x: number;           // place on the map, 0 to 1
  y: number;
}

/** `target` builds on `source`. Both are positions in IdeaMapData.ideas. */
export interface IdeaLink {
  source: number;
  target: number;
  stated: boolean;     // false when the book never says it; then there's no quote or page
  how: string;
  quote: string;
  page_label: string;
}

export interface IdeaMapData {
  chapters: IdeaChapter[];
  ideas: Idea[];
  links: IdeaLink[];
}

export interface IdeaMapState {
  status: "none" | "reading" | "stopped" | "ready";
  done: number;            // chapters read so far
  total: number;
  reading: string | null;  // title of the chapter being read
  ideas_found: number;
  error: string | null;
  map: IdeaMapData | null;
}

// ---------------------------------------------------------------------------
// Study content types — returned by GET /study/theory/:id, /study/practical/:id
// ---------------------------------------------------------------------------

export interface Definition {
  term: string;
  definition: string;
}

export interface TheoryContent {
  explanation: string;
  key_points: string[];
  definitions: Definition[];
}

export interface PracticalExample {
  title: string;
  description: string;
  steps: string[];
}

export interface PracticalContent {
  overview: string;
  examples: PracticalExample[];
  tips: string[];
}

// ---------------------------------------------------------------------------
// Q&A types — returned by POST /qa/ask
// ---------------------------------------------------------------------------

export interface Citation {
  text: string;
  page_number: number | null;   // position in the PDF file
  page_label?: string | null;   // number printed on the page
  chapter_id: number | null;
  book_id: number | null;
}

export interface QAResponse {
  answer: string;
  citations: Citation[];
}

export interface QAMessage {
  id: number;
  bookId: number;
  topicId: number | null;   // null when asked about the whole book
  question: string;
  response?: QAResponse;    // no response and no error means still waiting
  error?: string;
}
