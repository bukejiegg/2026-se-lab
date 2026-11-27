PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
    salt BLOB NOT NULL,
    digest BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    delete_after INTEGER,
    job TEXT
);
CREATE TABLE IF NOT EXISTS members (
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    user INTEGER NOT NULL REFERENCES users,
    role TEXT NOT NULL CHECK(role IN ('owner','writer','reader')),
    exited INTEGER,
    PRIMARY KEY(book,user)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_owner
    ON members(book) WHERE role='owner' AND exited IS NULL;
CREATE TABLE IF NOT EXISTS invites (
    digest TEXT PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    expires INTEGER NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE(book,name)
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    author INTEGER NOT NULL REFERENCES users,
    payer INTEGER NOT NULL REFERENCES users,
    category INTEGER NOT NULL REFERENCES categories,
    kind TEXT NOT NULL CHECK(kind IN ('expense','income')),
    amount INTEGER NOT NULL CHECK(amount BETWEEN 1 AND 10000000000),
    day TEXT NOT NULL,
    note TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','pending','approved','rejected','void')),
    version INTEGER NOT NULL DEFAULT 1,
    reason TEXT NOT NULL DEFAULT '',
    source INTEGER REFERENCES entries
);
CREATE INDEX IF NOT EXISTS book_days ON entries(book,day,id);
CREATE TABLE IF NOT EXISTS administrators (
    user INTEGER PRIMARY KEY REFERENCES users
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    entry INTEGER NOT NULL REFERENCES entries ON DELETE CASCADE,
    reporter INTEGER NOT NULL REFERENCES users,
    description TEXT NOT NULL,
    consent INTEGER NOT NULL DEFAULT 0,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS shares (
    entry INTEGER NOT NULL REFERENCES entries ON DELETE CASCADE,
    user INTEGER NOT NULL REFERENCES users,
    cents INTEGER NOT NULL CHECK(cents>=0),
    PRIMARY KEY(entry,user)
);
CREATE TABLE IF NOT EXISTS budgets (
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    month TEXT NOT NULL,
    category INTEGER NOT NULL,
    cents INTEGER NOT NULL,
    PRIMARY KEY(book,month,category)
);
CREATE TABLE IF NOT EXISTS requests (
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    user INTEGER NOT NULL,
    key TEXT NOT NULL,
    body TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(book,user,key)
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    key TEXT NOT NULL,
    created INTEGER NOT NULL,
    UNIQUE(book,sequence),
    UNIQUE(book,key)
);
CREATE TABLE IF NOT EXISTS postings (
    snapshot INTEGER NOT NULL REFERENCES snapshots ON DELETE CASCADE,
    entry INTEGER NOT NULL,
    version INTEGER NOT NULL,
    user INTEGER NOT NULL,
    delta INTEGER NOT NULL,
    PRIMARY KEY(snapshot,entry,user)
);
CREATE TABLE IF NOT EXISTS transfers (
    snapshot INTEGER NOT NULL REFERENCES snapshots ON DELETE CASCADE,
    sender INTEGER NOT NULL,
    receiver INTEGER NOT NULL,
    cents INTEGER NOT NULL CHECK(cents>0),
    PRIMARY KEY(snapshot,sender,receiver)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    book INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
    actor INTEGER NOT NULL REFERENCES users,
    created INTEGER NOT NULL,
    action TEXT NOT NULL,
    entry INTEGER,
    previous TEXT,
    current TEXT
);
