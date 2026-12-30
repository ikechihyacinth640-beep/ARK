"""Conditional, local retrieval of explicitly owner-saved notes.

Inspired by conditional memory in large models, not a neural memory layer.
Uses SQLite FTS5 if available; no embedding download, external service or
automatic collection of conversations, model reasoning or user documents.
"""
import re
import sqlite3

STOP = frozenset("""a an the to from of and or is are was were what where when
who why how can could should would do does did please me my your you i it
this that these those in on for by with at be have has had only tell
give explain about show note notes remember recall information""".split())


def tokens(text):
    return list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", text.casefold())
                              if 2 <= len(w) <= 64 and w not in STOP))[:24]


def initialize(db):
    """Index existing notes once, maintain the index transactionally thereafter."""
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_index USING fts5(note, content='memory', content_rowid='rowid')")
    except sqlite3.OperationalError as exc:
        if 'no such module' in str(exc).lower():
            return False
        raise
    created = db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='memory_index_insert'").fetchone()
    db.execute("""CREATE TRIGGER IF NOT EXISTS memory_index_insert AFTER INSERT ON memory BEGIN
        INSERT INTO memory_index(rowid,note) VALUES(new.rowid,new.note); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS memory_index_delete AFTER DELETE ON memory BEGIN
        INSERT INTO memory_index(memory_index,rowid,note) VALUES('delete',old.rowid,old.note); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS memory_index_update AFTER UPDATE ON memory BEGIN
        INSERT INTO memory_index(memory_index,rowid,note) VALUES('delete',old.rowid,old.note);
        INSERT INTO memory_index(rowid,note) VALUES(new.rowid,new.note); END""")
    if not created:
        db.execute("INSERT INTO memory_index(memory_index) VALUES('rebuild')")
    return True


def retrieve(db, question, *, fts_available=True):
    terms = tokens(question)
    if not terms:
        return []
    if fts_available:
        # Tokenized terms cannot introduce FTS operators or SQL syntax.
        query = " OR ".join('"' + word + '"' for word in terms)
        rows = db.execute("""SELECT memory.note FROM memory_index
            JOIN memory ON memory.rowid=memory_index.rowid
            WHERE memory_index MATCH ?
            ORDER BY bm25(memory_index), memory.created DESC, memory.id LIMIT 3""", (query,)).fetchall()
        return [row[0] for row in rows]
    # Compatibility fallback is bounded and intentionally does not use generic stopwords.
    rows = db.execute("SELECT note FROM memory ORDER BY created DESC, id LIMIT 100").fetchall()
    words = set(terms)
    ranked = [(len(words & set(tokens(note))), -i, note) for i,(note,) in enumerate(rows)]
    return [note for count,_,note in sorted(ranked, reverse=True)[:3] if count]
