CREATE TABLE batch_plans (
    reference TEXT PRIMARY KEY,
    version INTEGER NOT NULL CHECK(version >= 1),
    state TEXT NOT NULL CHECK(state IN ('proposed', 'settled')),
    contract TEXT NOT NULL REFERENCES feature_contracts(name),
    epoch INTEGER NOT NULL,
    total_score REAL NOT NULL DEFAULT 0,
    settled_version INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE batch_bands (
    plan TEXT NOT NULL REFERENCES batch_plans(reference),
    position INTEGER NOT NULL,
    group_name TEXT NOT NULL,
    result INTEGER NOT NULL REFERENCES availability_results(id),
    PRIMARY KEY(plan, position)
);
CREATE TABLE batch_assignments (
    plan TEXT NOT NULL REFERENCES batch_plans(reference),
    version INTEGER NOT NULL,
    position INTEGER NOT NULL,
    opening TEXT NOT NULL REFERENCES openings(code),
    score REAL NOT NULL,
    opening_revision INTEGER NOT NULL,
    room_revision INTEGER NOT NULL,
    reading TEXT NOT NULL REFERENCES sound_readings(code),
    commitment TEXT REFERENCES commitments(reference),
    PRIMARY KEY(plan, version, position),
    UNIQUE(plan, version, opening)
);
