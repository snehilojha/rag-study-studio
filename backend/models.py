"""Database and domain models."""
from sqlmodel import SQLModel, Field, Relationship
from enum import Enum
from typing import Optional, List
from datetime import datetime, timezone
from sqlalchemy import JSON, Column 

class BookStatus(str, Enum):
    """Enumeration for book processing status."""
    pending = "pending"
    processing = 'processing'
    ready = 'ready'
    failed = 'failed'

class Book(SQLModel, table=True):
    """Represents a book in the system."""
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    author: str
    file_path: str
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: BookStatus = Field(default=BookStatus.pending)
    # How the chapter/topic structure was arrived at: "toc" when read from the
    # PDF's table of contents, "flat" when the TOC was unusable and the book is
    # presented as a single span. The UI says which.
    structure_source: str = Field(default="toc")

    chapters: List["Chapter"] = Relationship(back_populates="book",sa_relationship_kwargs = {"cascade": "all, delete-orphan"},)
    idea_map: Optional["IdeaMap"] = Relationship(back_populates="book", sa_relationship_kwargs={"cascade": "all, delete-orphan", "uselist": False})

class Chapter(SQLModel, table=True):
    """Represents a chapter of a book."""
    id: Optional[int] = Field(default=None, primary_key=True)
    book_id: int = Field(foreign_key='book.id')
    title: str
    order_index: int
    start_page: int
    end_page: int
    summary: Optional[str] = Field(default=None)

    book: Optional[Book] = Relationship(back_populates="chapters")
    topics: List["Topic"] = Relationship(back_populates="chapter", sa_relationship_kwargs={"cascade": "all, delete-orphan"})

class Topic(SQLModel, table=True):
    """Represents a topic extracted from a chapter."""
    id: Optional[int] = Field(default=None, primary_key=True)
    chapter_id: int = Field(foreign_key='chapter.id')
    title: str
    order_index: int
    start_page: int
    end_page: int
    summary: Optional[str] = Field(default=None)

    chapter: Optional[Chapter] = Relationship(back_populates="topics")
    quiz_questions: List["QuizQuestion"] = Relationship(back_populates="topic", sa_relationship_kwargs={"cascade": "all, delete-orphan"})
    outgoing_edges: List["ConceptEdge"] = Relationship(back_populates="source_topic", sa_relationship_kwargs={"foreign_keys": "[ConceptEdge.source_topic_id]", "cascade": "all, delete-orphan"})
    incoming_edges: List["ConceptEdge"] = Relationship(back_populates="target_topic", sa_relationship_kwargs={"foreign_keys": "[ConceptEdge.target_topic_id]", "cascade": "all, delete"})

class IdeaMapStatus(str, Enum):
    """Enumeration for how far a book's idea map is."""
    reading = "reading"
    stopped = "stopped"  # cut off partway; the chapters read so far are saved
    ready = "ready"

class IdeaMap(SQLModel, table=True):
    """How a book's ideas build on each other. One per book, made once and kept."""
    book_id: int = Field(foreign_key='book.id', primary_key=True)
    status: IdeaMapStatus = Field(default=IdeaMapStatus.reading)
    run: str = Field(default="")  # which background read may write here
    error: Optional[str] = Field(default=None)
    sections: List[dict] = Field(default_factory=list, sa_column=Column(JSON))  # what gets read, in order
    replies: List[dict] = Field(default_factory=list, sa_column=Column(JSON))   # the AI's reply for each section read so far
    tidy: Optional[dict] = Field(default=None, sa_column=Column(JSON))          # its reply about names, once all are read
    result: Optional[dict] = Field(default=None, sa_column=Column(JSON))        # the finished map the page draws
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    book: Optional[Book] = Relationship(back_populates="idea_map")

class QuizQuestionType(str, Enum):
    """Enumeration for quiz question types."""
    multiple_choice = "multiple_choice"
    true_false = "true_false"
    short_answer = "short_answer"

class QuizQuestion(SQLModel, table=True):
    """Represents a quiz question related to a topic."""
    id: Optional[int] = Field(default=None, primary_key=True)
    topic_id: int = Field(foreign_key='topic.id')
    order_index: int
    question: str
    question_type: QuizQuestionType
    options: Optional[List[str]] = Field(default=None, sa_column=Column(JSON)) # only for multiple choice
    correct_answer: Optional[str] = Field(default=None) # for multiple choice and true/false, store the correct option; for short answer, store the expected answer
    explanation: Optional[str] = Field(default=None) # explanation for the correct answer

    topic: Optional[Topic] = Relationship(back_populates='quiz_questions')
    attempts: List["QuizAttempt"] = Relationship(back_populates="question", sa_relationship_kwargs={"cascade": "all, delete-orphan"})

class QuizAttempt(SQLModel, table=True):
    """Represents a user's attempt at a quiz question."""
    id: Optional[int] = Field(default=None, primary_key=True)
    question_id: int = Field(foreign_key='quizquestion.id')
    user_answer: str
    is_correct: bool
    attempted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    question: Optional[QuizQuestion] = Relationship(back_populates="attempts")

class EdgeType(str, Enum):
    """Enumeration for concept graph edge types."""
    prerequisite = "prerequisite"
    extension = "extension"
    application = "application"
    contrast = "contrast"

class ConceptEdge(SQLModel, table=True):
    """Represents a directed edge in the concept graph between two topics."""
    id: Optional[int] = Field(default=None, primary_key=True)
    source_topic_id: int = Field(foreign_key='topic.id')
    target_topic_id: int = Field(foreign_key='topic.id')
    edge_type: EdgeType

    source_topic: Optional[Topic] = Relationship(
        back_populates="outgoing_edges",
        sa_relationship_kwargs={"foreign_keys": "[ConceptEdge.source_topic_id]"}
    )
    target_topic: Optional[Topic] = Relationship(
        back_populates="incoming_edges",
        sa_relationship_kwargs={"foreign_keys": "[ConceptEdge.target_topic_id]"}
    )