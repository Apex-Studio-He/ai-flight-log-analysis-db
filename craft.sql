-- Additive extension for both newly migrated and already populated v2 databases.
CREATE TABLE IF NOT EXISTS airframe_classes (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    firmware TEXT NOT NULL,
    profile_json TEXT NOT NULL CHECK(json_valid(profile_json))
);
CREATE TABLE IF NOT EXISTS craft_models (
    id TEXT PRIMARY KEY,
    brand TEXT NOT NULL,
    name TEXT NOT NULL,
    class_id TEXT NOT NULL REFERENCES airframe_classes(id),
    firmware TEXT NOT NULL CHECK(firmware IN ('bf','inav','ap','dji')),
    confidence TEXT NOT NULL CHECK(confidence IN ('official_spec','community_typical','archetype_baseline')),
    specs_json TEXT NOT NULL CHECK(json_valid(specs_json)),
    builtin INTEGER NOT NULL CHECK(builtin IN (0,1))
);
CREATE INDEX IF NOT EXISTS crafts_by_class ON craft_models(class_id,brand);
CREATE TABLE IF NOT EXISTS craft_aliases (
    normalized TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    model_id TEXT NOT NULL REFERENCES craft_models(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS aliases_by_model ON craft_aliases(model_id);
CREATE TABLE IF NOT EXISTS web_cache (
    cache_key TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    fetched_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS web_cache_expiry ON web_cache(expires_at);
