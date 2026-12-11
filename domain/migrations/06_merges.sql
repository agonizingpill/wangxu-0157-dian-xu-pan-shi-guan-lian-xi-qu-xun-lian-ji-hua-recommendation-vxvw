CREATE TABLE member_merges (
    record_id TEXT PRIMARY KEY CHECK (length(trim(record_id)) BETWEEN 1 AND 64),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    "primary_id" TEXT NOT NULL REFERENCES members(record_id),
    "secondary_id" TEXT NOT NULL REFERENCES members(record_id),
    "retained_card" TEXT CHECK ("retained_card" IN ('primary', 'secondary')) NOT NULL,
    "min_grade" INTEGER CHECK ("min_grade" BETWEEN 1 AND 8) NOT NULL,
    "max_grade" INTEGER CHECK ("max_grade" BETWEEN 1 AND 8) NOT NULL,
    "primary_min_grade" INTEGER CHECK ("primary_min_grade" BETWEEN 1 AND 8) NOT NULL,
    "primary_max_grade" INTEGER CHECK ("primary_max_grade" BETWEEN 1 AND 8) NOT NULL,
    "secondary_min_grade" INTEGER CHECK ("secondary_min_grade" BETWEEN 1 AND 8) NOT NULL,
    "secondary_max_grade" INTEGER CHECK ("secondary_max_grade" BETWEEN 1 AND 8) NOT NULL,
    CHECK ("primary_id" != "secondary_id"),
    CHECK ("min_grade" <= "max_grade"),
    CHECK ("max_grade" - "min_grade" <= 3),
    CHECK ("primary_min_grade" <= "primary_max_grade"),
    CHECK ("secondary_min_grade" <= "secondary_max_grade")
);
CREATE UNIQUE INDEX member_merges_secondary
    ON member_merges ("secondary_id");
CREATE INDEX member_merges_primary
    ON member_merges ("primary_id", record_id);

CREATE TABLE member_merges_revisions (
    record_id TEXT NOT NULL REFERENCES member_merges(record_id),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    snapshot TEXT NOT NULL CHECK(json_valid(snapshot)),
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(record_id, revision)
);
CREATE TRIGGER member_merges_capture_insert
AFTER INSERT ON member_merges
BEGIN
    INSERT INTO member_merges_revisions (record_id, revision, snapshot)
    VALUES (new.record_id, new.revision, json_object('primary_id', new."primary_id", 'secondary_id', new."secondary_id", 'retained_card', new."retained_card", 'min_grade', new."min_grade", 'max_grade', new."max_grade"));
END;
CREATE TRIGGER member_merges_capture_revision
AFTER UPDATE ON member_merges
BEGIN
    SELECT CASE WHEN old.record_id != new.record_id OR new.revision != old.revision + 1
                THEN RAISE(ABORT, 'A revised record must keep its identity and advance one revision') END;
    INSERT INTO member_merges_revisions (record_id, revision, snapshot)
    VALUES (new.record_id, new.revision, json_object('primary_id', new."primary_id", 'secondary_id', new."secondary_id", 'retained_card', new."retained_card", 'min_grade', new."min_grade", 'max_grade', new."max_grade"));
END;
