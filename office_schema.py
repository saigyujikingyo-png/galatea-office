"""Schema additive to the existing single Central ledger. Version 0 is the original demo."""

from pathlib import Path
from office_storage import snapshot

VERSION = 1
DDL = """
CREATE TABLE persons(id TEXT PRIMARY KEY);
CREATE TABLE projects(id TEXT PRIMARY KEY);
CREATE TABLE members(person TEXT REFERENCES persons, project TEXT REFERENCES projects, PRIMARY KEY(person,project));
CREATE TABLE teams(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects);
CREATE TABLE team_members(person TEXT REFERENCES persons, team TEXT REFERENCES teams, PRIMARY KEY(person,team));
CREATE TABLE auth(token TEXT PRIMARY KEY, person TEXT NOT NULL REFERENCES persons, expires REAL NOT NULL);
CREATE TABLE docs(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects, title TEXT NOT NULL, head TEXT, epoch INTEGER NOT NULL DEFAULT 0);
CREATE TABLE versions(id TEXT PRIMARY KEY, doc TEXT NOT NULL REFERENCES docs, parent TEXT, source TEXT NOT NULL, author TEXT NOT NULL REFERENCES persons, kind TEXT NOT NULL, blob TEXT NOT NULL, bytes INTEGER NOT NULL, created REAL NOT NULL);
CREATE INDEX versions_doc ON versions(doc,created);
CREATE TABLE reviews(draft TEXT PRIMARY KEY REFERENCES versions, actor TEXT NOT NULL REFERENCES persons, reviewed REAL NOT NULL);
CREATE TABLE grants(doc TEXT REFERENCES docs, whom TEXT, action TEXT, expires REAL, PRIMARY KEY(doc,whom,action));
CREATE TABLE requests(id TEXT PRIMARY KEY, doc TEXT REFERENCES docs, actor TEXT NOT NULL REFERENCES persons, action TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE receipts(actor TEXT, op TEXT, nonce TEXT, digest TEXT NOT NULL, reply TEXT NOT NULL, PRIMARY KEY(actor,op,nonce));
CREATE TABLE changes(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE work(task INTEGER PRIMARY KEY REFERENCES tasks, selector TEXT NOT NULL, doc TEXT NOT NULL REFERENCES docs, pinned TEXT, deadline REAL NOT NULL, budget INTEGER NOT NULL, adapter TEXT NOT NULL, last_sig TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', cursor INTEGER NOT NULL DEFAULT 0);
CREATE INDEX work_deps ON work(doc,selector);
CREATE TABLE observations(attempt INTEGER PRIMARY KEY REFERENCES attempts, doc TEXT NOT NULL, version TEXT, sig TEXT NOT NULL);
CREATE TABLE projections(mail INTEGER PRIMARY KEY REFERENCES mail, doc TEXT NOT NULL, source TEXT);
CREATE TABLE workspaces(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES persons, task INTEGER REFERENCES tasks, title TEXT NOT NULL, bytes BLOB NOT NULL, expires REAL NOT NULL, source_signature TEXT);
CREATE TABLE proposals(id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES persons, doc TEXT NOT NULL REFERENCES docs, version TEXT NOT NULL REFERENCES versions, dest TEXT NOT NULL, purpose TEXT NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL, expires REAL NOT NULL, risk TEXT NOT NULL, state TEXT NOT NULL, terminal TEXT);
CREATE TABLE connectors(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects, revision INTEGER NOT NULL, value TEXT NOT NULL, online INTEGER NOT NULL);
CREATE TABLE syncs(actor TEXT, source TEXT REFERENCES connectors, cursor INTEGER NOT NULL, PRIMARY KEY(actor,source));
CREATE TABLE tool_audit(id INTEGER PRIMARY KEY, actor TEXT, task INTEGER, op TEXT, sources TEXT, at REAL);
PRAGMA user_version=1;
"""


def migrate(db, path, existing):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, VERSION):
        raise ValueError("Unsupported Office schema")
    if version == 0:
        if existing:
            target = Path(path).with_suffix(".pre-alpha.sqlite")
            if target.exists():
                # Never overwrite an earlier recovery point.
                from uuid import uuid4

                target = target.with_name(target.name + "." + uuid4().hex)
            snapshot(db, target)
        db.executescript("BEGIN IMMEDIATE;\n" + DDL + "\nCOMMIT;")
