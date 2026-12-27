import { create } from "zustand";

import * as api from "../api/client";
import type { Book, Chapter, Topic, IdeaMapState } from "../types";
import { useStudyStore } from "./useStudyStore";

interface BookStore {
  // State
  books: Book[];
  booksLoaded: boolean; // true once the library has loaded, even if it's empty
  selectedBook: Book | null;
  chapters: Chapter[];
  allTopics: Topic[];
  ideaMap: IdeaMapState | null;
  mapError: string | null; // why building the map didn't start; the map's own error is in ideaMap
  isLoading: boolean;
  error: string | null;

  // Actions
  fetchBooks: () => Promise<void>;
  uploadBook: (file: File) => Promise<void>;
  deleteBook: (bookId: number) => Promise<void>;
  selectBook: (book: Book) => Promise<void>;
  fetchAllTopics: (bookId: number) => Promise<void>;
  fetchIdeaMap: (bookId: number) => Promise<void>;
  buildIdeaMap: (bookId: number) => Promise<void>;
}

export const useBookStore = create<BookStore>((set, get) => ({
  books: [],
  booksLoaded: false,
  selectedBook: null,
  chapters: [],
  allTopics: [],
  ideaMap: null,
  mapError: null,
  isLoading: false,
  error: null,

  fetchBooks: async () => {
    set({ isLoading: true, error: null });
    try {
      const books = await api.getBooks();
      set({ books, booksLoaded: true });
    } catch (e) {
      set({ error: `Couldn't load your library. ${(e as Error).message}` });
    } finally {
      set({ isLoading: false });
    }
  },

  uploadBook: async (file) => {
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      set({ error: `"${file.name}" isn't a PDF.` });
      return;
    }
    set({ isLoading: true, error: null });
    try {
      const book = await api.uploadBook(file);
      set((state) => ({ books: [book, ...state.books] }));
    } catch (e) {
      set({ error: `Couldn't add "${file.name}". ${(e as Error).message}` });
      // A book that failed partway is still saved, marked Failed. Show it so it can be deleted.
      const books = await api.getBooks().catch(() => null);
      if (books) set({ books });
    } finally {
      set({ isLoading: false });
    }
  },

  deleteBook: async (bookId) => {
    set({ isLoading: true, error: null });
    try {
      await api.deleteBook(bookId);
      // The next book can reuse this one's topic IDs, so drop its saved lessons.
      useStudyStore.getState().clearLessons();
      const { selectedBook } = get();
      set((state) => ({
        books: state.books.filter((b) => b.id !== bookId),
        selectedBook: selectedBook?.id === bookId ? null : selectedBook,
        chapters: selectedBook?.id === bookId ? [] : state.chapters,
        allTopics: selectedBook?.id === bookId ? [] : state.allTopics,
        ideaMap: selectedBook?.id === bookId ? null : state.ideaMap,
      }));
    } catch (e) {
      set({ error: `Couldn't delete the book. ${(e as Error).message}` });
    } finally {
      set({ isLoading: false });
    }
  },

  /** Open a book: load its chapters, topics and idea map together. */
  selectBook: async (book) => {
    set({ selectedBook: book, chapters: [], allTopics: [], ideaMap: null, mapError: null, error: null, isLoading: true });
    const stillOpen = () => get().selectedBook?.id === book.id;
    try {
      const [chapters, allTopics, ideaMap] = await Promise.all([
        api.getChapters(book.id),
        api.getAllTopicsForBook(book.id),
        api.getIdeaMap(book.id),
      ]);
      if (stillOpen()) set({ chapters, allTopics, ideaMap });
    } catch (e) {
      if (stillOpen()) set({ error: `Couldn't load this book. ${(e as Error).message}` });
    } finally {
      if (stillOpen()) set({ isLoading: false });
    }
  },

  fetchAllTopics: async (bookId) => {
    try {
      const allTopics = await api.getAllTopicsForBook(bookId);
      set({ allTopics });
    } catch (e) {
      set({ error: `Couldn't load this book's topics. ${(e as Error).message}` });
    }
  },

  /** Check on a map that's being read. A failed check is skipped: the next one comes in seconds. */
  fetchIdeaMap: async (bookId) => {
    const ideaMap = await api.getIdeaMap(bookId).catch(() => null);
    if (ideaMap && get().selectedBook?.id === bookId) set({ ideaMap });
  },

  buildIdeaMap: async (bookId) => {
    set({ mapError: null });
    try {
      const ideaMap = await api.buildIdeaMap(bookId);
      if (get().selectedBook?.id === bookId) set({ ideaMap });
    } catch (e) {
      if (get().selectedBook?.id === bookId) set({ mapError: `Couldn't start. ${(e as Error).message}` });
    }
  },
}));
