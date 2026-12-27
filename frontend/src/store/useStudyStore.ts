import { create } from "zustand";

import * as api from "../api/client";
import type { TheoryContent, PracticalContent, QAMessage, TopicConnection } from "../types";

interface StudyStore {
  // Per-topic content — keyed by topicId so revisiting a topic is instant
  theory: Record<number, TheoryContent>;
  practical: Record<number, PracticalContent>;
  topicConnections: Record<number, TopicConnection[]>;

  // Why a topic's content failed to load — keyed like "theory:45", so an error
  // only shows in the panel it belongs to. No content and no error means loading.
  errors: Record<string, string>;

  // Q&A thread — resets when the user navigates to a new topic
  qaMessages: QAMessage[];

  // Actions
  fetchTheory: (topicId: number) => Promise<void>;
  fetchPractical: (topicId: number) => Promise<void>;
  fetchTopicConnections: (topicId: number) => Promise<void>;
  askQuestion: (bookId: number, question: string, topicId: number | null) => Promise<void>;
  retryQuestion: (id: number) => Promise<void>;
  clearQA: () => void;
  clearLessons: () => void;
}

// Requests on their way. Each lesson is a paid AI call, so never ask twice at once.
const inFlight = new Set<string>();

let nextMessageId = 1;

export const useStudyStore = create<StudyStore>((set, get) => {
  async function load<T>(key: string, fetchIt: () => Promise<T>, save: (value: T) => void) {
    if (inFlight.has(key)) return;
    inFlight.add(key);
    set((state) => ({ errors: { ...state.errors, [key]: "" } }));
    try {
      save(await fetchIt());
    } catch (e) {
      set((state) => ({ errors: { ...state.errors, [key]: (e as Error).message } }));
    } finally {
      inFlight.delete(key);
    }
  }

  // Does nothing if the message is gone, so a late answer can't land in another topic's thread.
  function updateMessage(id: number, changes: Partial<QAMessage>) {
    set((state) => ({
      qaMessages: state.qaMessages.map((m) => (m.id === id ? { ...m, ...changes } : m)),
    }));
  }

  async function sendQuestion(id: number) {
    const message = get().qaMessages.find((m) => m.id === id);
    if (!message) return;
    updateMessage(id, { error: undefined });
    try {
      const response = await api.askQuestion(message.bookId, message.question, message.topicId);
      updateMessage(id, { response });
    } catch (e) {
      updateMessage(id, { error: (e as Error).message });
    }
  }

  return {
    theory: {},
    practical: {},
    topicConnections: {},
    errors: {},
    qaMessages: [],

    fetchTheory: async (topicId) => {
      if (get().theory[topicId]) return;
      await load(`theory:${topicId}`, () => api.getTheory(topicId), (content) =>
        set((state) => ({ theory: { ...state.theory, [topicId]: content } })));
    },

    fetchPractical: async (topicId) => {
      if (get().practical[topicId]) return;
      await load(`practical:${topicId}`, () => api.getPractical(topicId), (content) =>
        set((state) => ({ practical: { ...state.practical, [topicId]: content } })));
    },

    fetchTopicConnections: async (topicId) => {
      if (get().topicConnections[topicId]) return;
      await load(`connections:${topicId}`, () => api.getTopicConnections(topicId), (connections) =>
        set((state) => ({ topicConnections: { ...state.topicConnections, [topicId]: connections } })));
    },

    askQuestion: async (bookId, question, topicId) => {
      const id = nextMessageId++;
      set((state) => ({ qaMessages: [...state.qaMessages, { id, bookId, topicId, question }] }));
      await sendQuestion(id);
    },

    retryQuestion: sendQuestion,

    clearQA: () => set({ qaMessages: [] }),

    clearLessons: () => set({ theory: {}, practical: {}, topicConnections: {}, errors: {}, qaMessages: [] }),
  };
});
