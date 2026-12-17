CREATE TABLE IF NOT EXISTS auth_limits (bucket TEXT PRIMARY KEY, slot INTEGER NOT NULL, hits INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS auth_limits_slot ON auth_limits(slot);

CREATE TABLE IF NOT EXISTS workspace_owner (
  id INTEGER PRIMARY KEY CHECK(id=1),
  username TEXT NOT NULL,
  password_salt TEXT NOT NULL CHECK(length(password_salt)=22),
  password_tag TEXT NOT NULL CHECK(length(password_tag)=43),
  session_version TEXT NOT NULL CHECK(length(session_version)=22),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1))
);
