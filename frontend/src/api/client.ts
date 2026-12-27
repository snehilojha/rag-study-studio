// API client — all calls to the FastAPI backend go through here.

import type {
  Book,
  Chapter,
  Topic,
  TopicConnection,
  IdeaMapState,
  TheoryContent,
  PracticalContent,
  QAResponse,
} from "../types";

const BASE_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000/api";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE_URL}${path}`, options);
  } catch {
    // The browser gives no reason, only "Failed to fetch".
    throw new Error("The backend didn't answer. Check that it's running, and its terminal for errors.");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body?.detail === "string" ? body.detail : `The backend returned error ${res.status}.`);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}


// Books


export function getBooks(): Promise<Book[]> {
  return request<Book[]>("/books/");
}

export function getBook(bookId: number): Promise<Book> {
  return request<Book>(`/books/${bookId}`);
}

export function uploadBook(file: File): Promise<Book> {
  const form = new FormData();
  form.append("file", file);
  return request<Book>("/books/", { method: "POST", body: form });
}

export function deleteBook(bookId: number): Promise<void> {
  return request<void>(`/books/${bookId}`, { method: "DELETE" });
}


// Chapters


export function getChapters(bookId: number): Promise<Chapter[]> {
  return request<Chapter[]>(`/chapters/${bookId}`);
}

export function getChapter(bookId: number, chapterId: number): Promise<Chapter> {
  return request<Chapter>(`/chapters/${bookId}/${chapterId}`);
}


// Topics


/** Fetch all topics for a book, each enriched with chapter metadata. */
export function getAllTopicsForBook(bookId: number): Promise<Topic[]> {
  return request<Topic[]>(`/topics/book/${bookId}`);
}


// Connections


/** Generate (or retrieve cached) connections for a specific topic. Persists new edges to DB. */
export function getTopicConnections(topicId: number): Promise<TopicConnection[]> {
  return request<TopicConnection[]>(`/study/connections/${topicId}`);
}


// Idea map


/** A book's idea map, or how far the AI has read. Never starts anything. */
export function getIdeaMap(bookId: number): Promise<IdeaMapState> {
  return request<IdeaMapState>(`/map/${bookId}`);
}

/** Start the AI read of a whole book, or carry on after the last saved chapter. Costs money. */
export function buildIdeaMap(bookId: number): Promise<IdeaMapState> {
  return request<IdeaMapState>(`/map/${bookId}`, { method: "POST" });
}


// Study content


/** Fetch theory content for a topic (explanation, key points, definitions). */
export function getTheory(topicId: number): Promise<TheoryContent> {
  return request<TheoryContent>(`/study/theory/${topicId}`);
}

/** Fetch practical content for a topic (overview, examples, tips). */
export function getPractical(topicId: number): Promise<PracticalContent> {
  return request<PracticalContent>(`/study/practical/${topicId}`);
}


// Q&A


/** Ask a question scoped to a topic (or the whole book if topicId is null). */
export function askQuestion(
  bookId: number,
  question: string,
  topicId: number | null,
): Promise<QAResponse> {
  return request<QAResponse>("/qa/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ book_id: bookId, question, topic_id: topicId }),
  });
}
