-- v2: one file may contain multiple segments and have several local aliases.
CREATE TABLE IF NOT EXISTS recordings (
    sha TEXT PRIMARY KEY, bytes INTEGER NOT NULL, format TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aliases (
    name TEXT NOT NULL, sha TEXT NOT NULL REFERENCES recordings,
    PRIMARY KEY(name, sha)
);
CREATE TABLE IF NOT EXISTS segments (
    sha TEXT NOT NULL REFERENCES recordings, segment INTEGER NOT NULL,
    firmware TEXT NOT NULL, version TEXT, target TEXT, config TEXT NOT NULL,
    PRIMARY KEY(sha,segment)
);
CREATE INDEX IF NOT EXISTS seg_fw ON segments(firmware,version,target);
CREATE TABLE IF NOT EXISTS aircraft (
    id TEXT PRIMARY KEY, description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS investigations (
    id TEXT NOT NULL, revision INTEGER NOT NULL,
    aircraft_id TEXT NOT NULL REFERENCES aircraft, firmware TEXT NOT NULL,
    title TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(id,revision)
);
CREATE INDEX IF NOT EXISTS by_aircraft ON investigations(aircraft_id,firmware);
CREATE INDEX IF NOT EXISTS by_status ON investigations(firmware,status);
CREATE TABLE IF NOT EXISTS symptoms (
    tag TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(tag,id,revision),
    FOREIGN KEY(id,revision) REFERENCES investigations
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT NOT NULL, revision INTEGER NOT NULL, seq INTEGER NOT NULL,
    kind TEXT NOT NULL, origin TEXT NOT NULL, note TEXT NOT NULL,
    sha TEXT, segment INTEGER,
    PRIMARY KEY(id,revision,seq),
    FOREIGN KEY(id,revision) REFERENCES investigations,
    FOREIGN KEY(sha,segment) REFERENCES segments,
    CHECK ((sha IS NULL) = (segment IS NULL))
);
CREATE INDEX IF NOT EXISTS symptoms_by_case ON symptoms(id,revision,tag);
CREATE INDEX IF NOT EXISTS names_by_digest ON aliases(sha,name);
CREATE INDEX IF NOT EXISTS by_recording ON events(sha,segment);
CREATE VIEW IF NOT EXISTS current_history AS
    SELECT i.* FROM investigations i WHERE NOT EXISTS
      (SELECT 1 FROM investigations j WHERE i.id=j.id AND j.revision>i.revision);
PRAGMA user_version=2;
