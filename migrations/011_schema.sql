-- Schema v11 for new archives only. No user rows.
CREATE TABLE metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE materials (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE result_outcomes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    source_label TEXT NOT NULL UNIQUE,
    display_it TEXT NOT NULL,
    description_it TEXT
);

CREATE TABLE samples (
    id INTEGER PRIMARY KEY,
    collection_epoch_ms INTEGER NOT NULL,
    utc_offset_min INTEGER NOT NULL DEFAULT 0,
    time_precision TEXT NOT NULL DEFAULT 'datetime' CHECK (
        time_precision IN ('datetime', 'date', 'unknown')
    ),
    material_id INTEGER REFERENCES materials(id),
    source TEXT,
    notes TEXT
);

CREATE INDEX idx_samples_collection_epoch_ms ON samples(collection_epoch_ms);

CREATE TABLE sample_comments (
    id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL REFERENCES samples(id) ON DELETE CASCADE,
    comment_type TEXT NOT NULL,
    author_label TEXT NOT NULL,
    comment_it TEXT NOT NULL,
    source TEXT NOT NULL,
    recorded_epoch_ms INTEGER NOT NULL
);

CREATE INDEX idx_sample_comments_sample_id ON sample_comments(sample_id);

CREATE TABLE examinations (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    name TEXT NOT NULL,
    UNIQUE(category_id, name)
);

CREATE TABLE analyses (
    id INTEGER PRIMARY KEY,
    examination_id INTEGER NOT NULL REFERENCES examinations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    default_unit TEXT,
    UNIQUE(examination_id, name)
);

CREATE TABLE test_events (
    id INTEGER PRIMARY KEY,
    event_epoch_ms INTEGER NOT NULL,
    utc_offset_min INTEGER NOT NULL DEFAULT 0,
    event_time_precision TEXT NOT NULL DEFAULT 'datetime' CHECK (
        event_time_precision IN ('datetime', 'date', 'unknown')
    ),
    examination_id INTEGER NOT NULL REFERENCES examinations(id),
    sample_id INTEGER REFERENCES samples(id),
    material_id INTEGER REFERENCES materials(id),
    location TEXT,
    overall_result TEXT,
    status TEXT,
    source TEXT,
    notes TEXT
);

CREATE INDEX idx_test_events_epoch_ms ON test_events(event_epoch_ms);
CREATE INDEX idx_test_events_exam ON test_events(examination_id);
CREATE INDEX idx_test_events_sample ON test_events(sample_id);

CREATE TABLE measurements (
    id INTEGER PRIMARY KEY,
    test_event_id INTEGER NOT NULL REFERENCES test_events(id) ON DELETE CASCADE,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    outcome_id INTEGER REFERENCES result_outcomes(id),
    numeric_value REAL,
    text_value TEXT,
    unit TEXT,
    interpretation TEXT,
    flag TEXT,
    status TEXT,
    received_epoch_ms INTEGER,
    received_utc_offset_min INTEGER,
    received_source TEXT,
    CHECK (
        outcome_id IS NOT NULL OR
        numeric_value IS NOT NULL OR
        text_value IS NOT NULL OR
        interpretation IS NOT NULL OR
        status IS NOT NULL
    ),
    UNIQUE(test_event_id, analysis_id)
);

CREATE INDEX idx_measurements_event ON measurements(test_event_id);
CREATE INDEX idx_measurements_analysis ON measurements(analysis_id);
CREATE INDEX idx_measurements_outcome ON measurements(outcome_id);

CREATE TABLE medical_journal_entries (
    id INTEGER PRIMARY KEY,
    encounter_epoch_ms INTEGER,
    encounter_utc_offset_min INTEGER,
    encounter_time_precision TEXT CHECK (
        encounter_time_precision IN ('datetime', 'date', 'unknown')
    ),
    authored_epoch_ms INTEGER,
    authored_utc_offset_min INTEGER,
    authored_time_precision TEXT CHECK (
        authored_time_precision IN ('datetime', 'date', 'unknown')
    ),
    encounter_type_it TEXT,
    department_it TEXT,
    facility_it TEXT,
    clinician_name TEXT,
    clinician_role_it TEXT,
    note_type_it TEXT,
    title_it TEXT,
    text_it TEXT NOT NULL,
    original_text_da TEXT NOT NULL,
    source_system TEXT NOT NULL DEFAULT 'Min Sundhedsplatform / MyChart',
    source_ref TEXT,
    notes TEXT
);

CREATE INDEX idx_medical_journal_encounter_epoch_ms
    ON medical_journal_entries(encounter_epoch_ms);
CREATE INDEX idx_medical_journal_authored_epoch_ms
    ON medical_journal_entries(authored_epoch_ms);

CREATE TABLE medical_journal_metadata (
    entry_id INTEGER NOT NULL
        REFERENCES medical_journal_entries(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (entry_id, key)
);

CREATE TABLE medical_journal_snapshots (
    id INTEGER PRIMARY KEY,
    entry_id INTEGER NOT NULL UNIQUE
        REFERENCES medical_journal_entries(id) ON DELETE CASCADE,
    as_of_epoch_ms INTEGER NOT NULL,
    generated_epoch_ms INTEGER NOT NULL,
    generated_by TEXT NOT NULL DEFAULT 'ChatGPT',
    model TEXT,
    assessment_version INTEGER NOT NULL DEFAULT 1,
    snapshot_it TEXT NOT NULL,
    uncertainties_it TEXT,
    CHECK (assessment_version >= 1)
);

CREATE INDEX idx_medical_journal_snapshots_as_of_epoch_ms
    ON medical_journal_snapshots(as_of_epoch_ms);

CREATE TABLE medical_journal_snapshot_measurements (
    snapshot_id INTEGER NOT NULL
        REFERENCES medical_journal_snapshots(id) ON DELETE CASCADE,
    measurement_id INTEGER NOT NULL
        REFERENCES measurements(id) ON DELETE CASCADE,
    relevance_it TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, measurement_id)
);

CREATE TABLE medical_journal_snapshot_entries (
    snapshot_id INTEGER NOT NULL
        REFERENCES medical_journal_snapshots(id) ON DELETE CASCADE,
    related_entry_id INTEGER NOT NULL
        REFERENCES medical_journal_entries(id) ON DELETE CASCADE,
    relevance_it TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, related_entry_id)
);

CREATE VIEW v_medical_journal AS
WITH timeline AS (
    SELECT
        j.*,
        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) AS timeline_ms,
        CASE
            WHEN j.encounter_epoch_ms IS NOT NULL
                THEN COALESCE(j.encounter_utc_offset_min, 0)
            ELSE COALESCE(j.authored_utc_offset_min, 0)
        END AS timeline_offset_min
    FROM medical_journal_entries AS j
)
SELECT
    CASE
        WHEN timeline_ms IS NULL THEN NULL
        ELSE
            CASE strftime(
                '%w',
                datetime(
                    timeline_ms / 1000.0,
                    'unixepoch',
                    printf('%+d minutes', timeline_offset_min)
                )
            )
                WHEN '0' THEN 'dom'
                WHEN '1' THEN 'lun'
                WHEN '2' THEN 'mar'
                WHEN '3' THEN 'mer'
                WHEN '4' THEN 'gio'
                WHEN '5' THEN 'ven'
                WHEN '6' THEN 'sab'
            END
            || ' ' || CAST(strftime(
                '%d',
                datetime(
                    timeline_ms / 1000.0,
                    'unixepoch',
                    printf('%+d minutes', timeline_offset_min)
                )
            ) AS INTEGER)
            || '-' || CAST(strftime(
                '%m',
                datetime(
                    timeline_ms / 1000.0,
                    'unixepoch',
                    printf('%+d minutes', timeline_offset_min)
                )
            ) AS INTEGER)
            || '-' || substr(strftime(
                '%Y',
                datetime(
                    timeline_ms / 1000.0,
                    'unixepoch',
                    printf('%+d minutes', timeline_offset_min)
                )
            ), 3, 2)
    END AS data,
    timeline_ms AS data_ms,
    encounter_type_it AS tipo,
    department_it AS reparto,
    facility_it AS struttura,
    clinician_name AS clinico,
    clinician_role_it AS ruolo,
    COALESCE(title_it, note_type_it) AS titolo,
    text_it AS nota,
    s.snapshot_it AS commento_ai
FROM timeline
LEFT JOIN medical_journal_snapshots AS s
    ON s.entry_id = timeline.id
ORDER BY data_ms DESC, tipo, titolo;

CREATE VIEW v_all_health_data AS
SELECT
    CASE strftime('%w', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min)))
        WHEN '0' THEN 'dom'
        WHEN '1' THEN 'lun'
        WHEN '2' THEN 'mar'
        WHEN '3' THEN 'mer'
        WHEN '4' THEN 'gio'
        WHEN '5' THEN 'ven'
        WHEN '6' THEN 'sab'
    END
        || ' ' || CAST(strftime('%d', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))) AS INTEGER)
        || '-' || CAST(strftime('%m', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))) AS INTEGER)
        || '-' || substr(strftime('%Y', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))), 3, 2)
        AS data,
    te.event_epoch_ms AS data_ms,
    CASE c.name
        WHEN 'microbiology' THEN 'Microbiologia'
        WHEN 'haematology' THEN 'Ematologia'
        WHEN 'fluid_electrolyte_balance' THEN 'Elettroliti'
        WHEN 'organ_markers' THEN 'Organi'
        WHEN 'endocrinology' THEN 'Endocrinologia'
        WHEN 'immunology_inflammation' THEN 'Infiammazione'
        WHEN 'coagulation' THEN 'Coagulazione'
        WHEN 'iron_metabolism' THEN 'Metabolismo del ferro'
        ELSE c.name
    END AS categoria,
    CASE
        WHEN a.name = 'Chlamydia trachomatis (TMA)' THEN 'Chlamydia'
        WHEN a.name = 'Neisseria gonorrhoeae (TMA)' THEN 'Gonorrea'
        WHEN e.name = 'Hæmoglobin;B' THEN 'Emoglobina'
        WHEN e.name = 'Leukocytter;B' THEN 'Leucociti'
        WHEN e.name = 'Trombocytter;B' THEN 'Piastrine'
        WHEN e.name = 'Vitamin B12;P' THEN 'Vitamina B12'
        WHEN e.name = 'Albumin;P' THEN 'Albumina'
        WHEN e.name = 'Natrium;P' THEN 'Sodio'
        WHEN e.name = 'eGFR /1,73m² (CKD-EPI)' THEN 'eGFR'
        WHEN e.name = 'Alanintransaminase [ALAT];P' THEN 'ALT'
        WHEN e.name = 'Amylase, pancreastype;P' THEN 'Amilasi pancreatica'
        WHEN e.name = 'Basisk fosfatase;P' THEN 'Fosfatasi alcalina'
        WHEN e.name = 'Thyrotropin [TSH];P' THEN 'TSH'
        WHEN e.name = 'C-reaktivt protein [CRP];P' THEN 'CRP'
        WHEN e.name = 'Kreatinin;P' THEN 'Creatinina'
        WHEN e.name = 'Koagulationsfaktor II+VII+X [INR];P' THEN 'INR'
        WHEN e.name = 'gamma-Glutamyltransferase;P' THEN 'GGT'
        WHEN e.name = 'Ferritin;P' THEN 'Ferritina'
        ELSE COALESCE(a.name, e.name)
    END AS esame,
    CASE
        WHEN ro.id IS NOT NULL THEN ro.display_it
        WHEN m.numeric_value IS NOT NULL THEN printf('%g', m.numeric_value)
        WHEN m.text_value = 'Beregnes ej' THEN 'Non calcolato'
        WHEN m.interpretation = 'Negativ' THEN 'Negativo'
        WHEN m.interpretation IS NOT NULL THEN m.interpretation
        WHEN m.text_value IS NOT NULL THEN m.text_value
        WHEN m.status IS NOT NULL THEN m.status
        ELSE te.overall_result
    END AS risultato,
    CASE COALESCE(m.unit, a.default_unit)
        WHEN '10^9/L' THEN '×10⁹/L'
        WHEN '10^-3 IU/L' THEN 'mIU/L'
        ELSE COALESCE(m.unit, a.default_unit)
    END AS unita,
    CASE m.flag
        WHEN 'high' THEN '↑'
        WHEN 'low' THEN '↓'
        WHEN 'not_calculated' THEN NULL
        ELSE m.flag
    END AS flag,
    CASE
        WHEN mat.name IS NULL THEN NULL
        WHEN mat.name = 'Urin' THEN 'Urina'
        WHEN mat.name = 'Podning' AND te.location = 'Svælg og rektum' THEN 'Tampone gola/retto'
        WHEN mat.name = 'Blod' THEN NULL
        WHEN te.location IS NOT NULL THEN mat.name || ' · ' || te.location
        ELSE mat.name
    END AS campione,
    CASE
        WHEN mat.name = 'Blod'
            AND te.event_time_precision = 'datetime'
            AND m.received_epoch_ms IS NOT NULL
            AND m.received_epoch_ms >= te.event_epoch_ms
        THEN
            CAST((m.received_epoch_ms - te.event_epoch_ms) / 86400000 AS INTEGER)
            || 'g '
            || CAST(((m.received_epoch_ms - te.event_epoch_ms) % 86400000) / 3600000 AS INTEGER)
            || 'h'
        ELSE NULL
    END AS tempo_referto
FROM test_events AS te
JOIN examinations AS e ON e.id = te.examination_id
JOIN categories AS c ON c.id = e.category_id
LEFT JOIN materials AS mat ON mat.id = te.material_id
LEFT JOIN measurements AS m ON m.test_event_id = te.id
LEFT JOIN analyses AS a ON a.id = m.analysis_id
LEFT JOIN result_outcomes AS ro ON ro.id = m.outcome_id
ORDER BY te.event_epoch_ms DESC, categoria, esame;

CREATE VIEW v_health_timeline AS
WITH measurement_rows AS (
    SELECT
        CASE strftime('%w', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min)))
            WHEN '0' THEN 'dom'
            WHEN '1' THEN 'lun'
            WHEN '2' THEN 'mar'
            WHEN '3' THEN 'mer'
            WHEN '4' THEN 'gio'
            WHEN '5' THEN 'ven'
            WHEN '6' THEN 'sab'
        END
            || ' ' || CAST(strftime('%d', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))) AS INTEGER)
            || '-' || CAST(strftime('%m', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))) AS INTEGER)
            || '-' || substr(strftime('%Y', datetime(te.event_epoch_ms / 1000.0, 'unixepoch', printf('%+d minutes', te.utc_offset_min))), 3, 2)
            AS data,
        te.event_epoch_ms AS data_ms,
        'Esami' AS tipo,
        CASE
            WHEN a.name = 'Chlamydia trachomatis (TMA)' THEN 'Chlamydia'
            WHEN a.name = 'Neisseria gonorrhoeae (TMA)' THEN 'Gonorrea'
            WHEN e.name = 'Hæmoglobin;B' THEN 'Emoglobina'
            WHEN e.name = 'Leukocytter;B' THEN 'Leucociti'
            WHEN e.name = 'Trombocytter;B' THEN 'Piastrine'
            WHEN e.name = 'Vitamin B12;P' THEN 'Vitamina B12'
            WHEN e.name = 'Albumin;P' THEN 'Albumina'
            WHEN e.name = 'Natrium;P' THEN 'Sodio'
            WHEN e.name = 'eGFR /1,73m² (CKD-EPI)' THEN 'eGFR'
            WHEN e.name = 'Alanintransaminase [ALAT];P' THEN 'ALT'
            WHEN e.name = 'Amylase, pancreastype;P' THEN 'Amilasi pancreatica'
            WHEN e.name = 'Basisk fosfatase;P' THEN 'Fosfatasi alcalina'
            WHEN e.name = 'Thyrotropin [TSH];P' THEN 'TSH'
            WHEN e.name = 'C-reaktivt protein [CRP];P' THEN 'CRP'
            WHEN e.name = 'Kreatinin;P' THEN 'Creatinina'
            WHEN e.name = 'Koagulationsfaktor II+VII+X [INR];P' THEN 'INR'
            WHEN e.name = 'gamma-Glutamyltransferase;P' THEN 'GGT'
            WHEN e.name = 'Ferritin;P' THEN 'Ferritina'
            ELSE COALESCE(a.name, e.name)
        END AS titolo,
        CASE c.name
            WHEN 'microbiology' THEN 'Microbiologia'
            WHEN 'haematology' THEN 'Ematologia'
            WHEN 'fluid_electrolyte_balance' THEN 'Elettroliti'
            WHEN 'organ_markers' THEN 'Organi'
            WHEN 'endocrinology' THEN 'Endocrinologia'
            WHEN 'immunology_inflammation' THEN 'Infiammazione'
            WHEN 'coagulation' THEN 'Coagulazione'
            WHEN 'iron_metabolism' THEN 'Metabolismo del ferro'
            ELSE c.name
        END AS sottotitolo,
        (
            CASE
                WHEN ro.id IS NOT NULL THEN ro.display_it
                WHEN m.numeric_value IS NOT NULL THEN printf('%g', m.numeric_value)
                WHEN m.text_value = 'Beregnes ej' THEN 'Non calcolato'
                WHEN m.interpretation = 'Negativ' THEN 'Negativo'
                WHEN m.interpretation IS NOT NULL THEN m.interpretation
                WHEN m.text_value IS NOT NULL THEN m.text_value
                WHEN m.status IS NOT NULL THEN m.status
                ELSE te.overall_result
            END
            ||
            CASE
                WHEN COALESCE(m.unit, a.default_unit) IS NULL THEN ''
                WHEN COALESCE(m.unit, a.default_unit) = '10^9/L' THEN ' ×10⁹/L'
                WHEN COALESCE(m.unit, a.default_unit) = '10^-3 IU/L' THEN ' mIU/L'
                ELSE ' ' || COALESCE(m.unit, a.default_unit)
            END
        ) AS valore,
        CASE m.flag
            WHEN 'high' THEN '↑'
            WHEN 'low' THEN '↓'
            WHEN 'not_calculated' THEN NULL
            ELSE m.flag
        END AS flag,
        CASE
            WHEN mat.name = 'Blod'
                AND te.event_time_precision = 'datetime'
                AND m.received_epoch_ms IS NOT NULL
                AND m.received_epoch_ms >= te.event_epoch_ms
            THEN
                CAST((m.received_epoch_ms - te.event_epoch_ms) / 86400000 AS INTEGER)
                || 'g '
                || CAST(((m.received_epoch_ms - te.event_epoch_ms) % 86400000) / 3600000 AS INTEGER)
                || 'h'
            ELSE NULL
        END AS tempo_referto,
        CASE
            WHEN mat.name IS NULL THEN NULL
            WHEN mat.name = 'Urin' THEN 'Urina'
            WHEN mat.name = 'Podning' AND te.location = 'Svælg og rektum' THEN 'Tampone gola/retto'
            WHEN te.location IS NOT NULL THEN mat.name || ' · ' || te.location
            ELSE mat.name
        END AS dettaglio,
        NULL AS commento_ai,
        'measurement' AS source_kind,
        m.id AS source_id
    FROM measurements AS m
    JOIN test_events AS te ON te.id = m.test_event_id
    JOIN analyses AS a ON a.id = m.analysis_id
    JOIN examinations AS e ON e.id = te.examination_id
    JOIN categories AS c ON c.id = e.category_id
    LEFT JOIN materials AS mat ON mat.id = te.material_id
    LEFT JOIN result_outcomes AS ro ON ro.id = m.outcome_id
),
journal_rows AS (
    SELECT
        CASE
            WHEN COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) IS NULL THEN NULL
            ELSE
                CASE strftime(
                    '%w',
                    datetime(
                        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) / 1000.0,
                        'unixepoch',
                        printf(
                            '%+d minutes',
                            CASE
                                WHEN j.encounter_epoch_ms IS NOT NULL
                                    THEN COALESCE(j.encounter_utc_offset_min, 0)
                                ELSE COALESCE(j.authored_utc_offset_min, 0)
                            END
                        )
                    )
                )
                    WHEN '0' THEN 'dom'
                    WHEN '1' THEN 'lun'
                    WHEN '2' THEN 'mar'
                    WHEN '3' THEN 'mer'
                    WHEN '4' THEN 'gio'
                    WHEN '5' THEN 'ven'
                    WHEN '6' THEN 'sab'
                END
                || ' ' || CAST(strftime(
                    '%d',
                    datetime(
                        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) / 1000.0,
                        'unixepoch',
                        printf(
                            '%+d minutes',
                            CASE
                                WHEN j.encounter_epoch_ms IS NOT NULL
                                    THEN COALESCE(j.encounter_utc_offset_min, 0)
                                ELSE COALESCE(j.authored_utc_offset_min, 0)
                            END
                        )
                    )
                ) AS INTEGER)
                || '-' || CAST(strftime(
                    '%m',
                    datetime(
                        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) / 1000.0,
                        'unixepoch',
                        printf(
                            '%+d minutes',
                            CASE
                                WHEN j.encounter_epoch_ms IS NOT NULL
                                    THEN COALESCE(j.encounter_utc_offset_min, 0)
                                ELSE COALESCE(j.authored_utc_offset_min, 0)
                            END
                        )
                    )
                ) AS INTEGER)
                || '-' || substr(strftime(
                    '%Y',
                    datetime(
                        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) / 1000.0,
                        'unixepoch',
                        printf(
                            '%+d minutes',
                            CASE
                                WHEN j.encounter_epoch_ms IS NOT NULL
                                    THEN COALESCE(j.encounter_utc_offset_min, 0)
                                ELSE COALESCE(j.authored_utc_offset_min, 0)
                            END
                        )
                    )
                ), 3, 2)
        END AS data,
        COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms) AS data_ms,
        'Journal' AS tipo,
        COALESCE(j.title_it, j.note_type_it, j.encounter_type_it, 'Nota clinica') AS titolo,
        trim(
            COALESCE(j.department_it, '')
            || CASE
                WHEN j.department_it IS NOT NULL AND j.clinician_name IS NOT NULL THEN ' · '
                ELSE ''
            END
            || COALESCE(j.clinician_name, '')
        ) AS sottotitolo,
        NULL AS valore,
        NULL AS flag,
        NULL AS tempo_referto,
        j.text_it AS dettaglio,
        s.snapshot_it AS commento_ai,
        'journal' AS source_kind,
        j.id AS source_id
    FROM medical_journal_entries AS j
    LEFT JOIN medical_journal_snapshots AS s ON s.entry_id = j.id
)
SELECT * FROM measurement_rows
UNION ALL
SELECT * FROM journal_rows
ORDER BY data_ms DESC, tipo, titolo;

CREATE VIEW v_test_turnaround AS
SELECT
    CASE strftime(
        '%w',
        datetime(
            te.event_epoch_ms / 1000.0,
            'unixepoch',
            printf('%+d minutes', te.utc_offset_min)
        )
    )
        WHEN '0' THEN 'dom'
        WHEN '1' THEN 'lun'
        WHEN '2' THEN 'mar'
        WHEN '3' THEN 'mer'
        WHEN '4' THEN 'gio'
        WHEN '5' THEN 'ven'
        WHEN '6' THEN 'sab'
    END
        || ' ' || CAST(strftime(
            '%d',
            datetime(
                te.event_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', te.utc_offset_min)
            )
        ) AS INTEGER)
        || '-' || CAST(strftime(
            '%m',
            datetime(
                te.event_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', te.utc_offset_min)
            )
        ) AS INTEGER)
        || '-' || substr(strftime(
            '%Y',
            datetime(
                te.event_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', te.utc_offset_min)
            )
        ), 3, 2)
        AS data_prelievo,
    te.event_epoch_ms AS data_ms,
    CASE c.name
        WHEN 'microbiology' THEN 'Microbiologia'
        WHEN 'haematology' THEN 'Ematologia'
        WHEN 'fluid_electrolyte_balance' THEN 'Elettroliti'
        WHEN 'organ_markers' THEN 'Organi'
        WHEN 'endocrinology' THEN 'Endocrinologia'
        WHEN 'immunology_inflammation' THEN 'Infiammazione'
        WHEN 'coagulation' THEN 'Coagulazione'
        WHEN 'iron_metabolism' THEN 'Metabolismo del ferro'
        ELSE c.name
    END AS categoria,
    CASE
        WHEN a.name = 'Chlamydia trachomatis (TMA)' THEN 'Chlamydia'
        WHEN a.name = 'Neisseria gonorrhoeae (TMA)' THEN 'Gonorrea'
        WHEN e.name = 'Hæmoglobin;B' THEN 'Emoglobina'
        WHEN e.name = 'Leukocytter;B' THEN 'Leucociti'
        WHEN e.name = 'Trombocytter;B' THEN 'Piastrine'
        WHEN e.name = 'Vitamin B12;P' THEN 'Vitamina B12'
        WHEN e.name = 'Albumin;P' THEN 'Albumina'
        WHEN e.name = 'Natrium;P' THEN 'Sodio'
        WHEN e.name = 'eGFR /1,73m² (CKD-EPI)' THEN 'eGFR'
        WHEN e.name = 'Alanintransaminase [ALAT];P' THEN 'ALT'
        WHEN e.name = 'Amylase, pancreastype;P' THEN 'Amilasi pancreatica'
        WHEN e.name = 'Basisk fosfatase;P' THEN 'Fosfatasi alcalina'
        WHEN e.name = 'Thyrotropin [TSH];P' THEN 'TSH'
        WHEN e.name = 'C-reaktivt protein [CRP];P' THEN 'CRP'
        WHEN e.name = 'Kreatinin;P' THEN 'Creatinina'
        WHEN e.name = 'Koagulationsfaktor II+VII+X [INR];P' THEN 'INR'
        WHEN e.name = 'gamma-Glutamyltransferase;P' THEN 'GGT'
        WHEN e.name = 'Ferritin;P' THEN 'Ferritina'
        ELSE COALESCE(a.name, e.name)
    END AS esame,
    m.received_epoch_ms AS ricevuto_ms,
    CASE
        WHEN te.event_time_precision = 'datetime'
            AND m.received_epoch_ms IS NOT NULL
            AND m.received_epoch_ms >= te.event_epoch_ms
        THEN m.received_epoch_ms - te.event_epoch_ms
        ELSE NULL
    END AS delta_ms,
    CASE
        WHEN te.event_time_precision = 'datetime'
            AND m.received_epoch_ms IS NOT NULL
            AND m.received_epoch_ms >= te.event_epoch_ms
        THEN
            CAST((m.received_epoch_ms - te.event_epoch_ms) / 86400000 AS INTEGER)
            || 'g '
            || CAST(((m.received_epoch_ms - te.event_epoch_ms) % 86400000) / 3600000 AS INTEGER)
            || 'h'
        ELSE NULL
    END AS delta
FROM measurements AS m
JOIN test_events AS te ON te.id = m.test_event_id
JOIN analyses AS a ON a.id = m.analysis_id
JOIN examinations AS e ON e.id = te.examination_id
JOIN categories AS c ON c.id = e.category_id
JOIN materials AS mat ON mat.id = te.material_id
WHERE mat.name = 'Blod'
  AND m.outcome_id IS NULL
ORDER BY te.event_epoch_ms DESC, esame;

CREATE VIEW v_health_measurement_history AS
SELECT
    m.id AS source_id,
    v.data,
    v.data_ms,
    v.esame,
    m.numeric_value,
    v.risultato,
    v.unita,
    v.flag,
    v.tempo_referto
FROM measurements AS m
JOIN test_events AS te ON te.id = m.test_event_id
JOIN analyses AS a ON a.id = m.analysis_id
JOIN examinations AS e ON e.id = te.examination_id
JOIN v_all_health_data AS v
    ON v.data_ms = te.event_epoch_ms
   AND v.esame = CASE
        WHEN a.name = 'Chlamydia trachomatis (TMA)' THEN 'Chlamydia'
        WHEN a.name = 'Neisseria gonorrhoeae (TMA)' THEN 'Gonorrea'
        WHEN e.name = 'Hæmoglobin;B' THEN 'Emoglobina'
        WHEN e.name = 'Leukocytter;B' THEN 'Leucociti'
        WHEN e.name = 'Trombocytter;B' THEN 'Piastrine'
        WHEN e.name = 'Vitamin B12;P' THEN 'Vitamina B12'
        WHEN e.name = 'Albumin;P' THEN 'Albumina'
        WHEN e.name = 'Natrium;P' THEN 'Sodio'
        WHEN e.name = 'eGFR /1,73m² (CKD-EPI)' THEN 'eGFR'
        WHEN e.name = 'Alanintransaminase [ALAT];P' THEN 'ALT'
        WHEN e.name = 'Amylase, pancreastype;P' THEN 'Amilasi pancreatica'
        WHEN e.name = 'Basisk fosfatase;P' THEN 'Fosfatasi alcalina'
        WHEN e.name = 'Thyrotropin [TSH];P' THEN 'TSH'
        WHEN e.name = 'C-reaktivt protein [CRP];P' THEN 'CRP'
        WHEN e.name = 'Kreatinin;P' THEN 'Creatinina'
        WHEN e.name = 'Koagulationsfaktor II+VII+X [INR];P' THEN 'INR'
        WHEN e.name = 'gamma-Glutamyltransferase;P' THEN 'GGT'
        WHEN e.name = 'Ferritin;P' THEN 'Ferritina'
        ELSE COALESCE(a.name, e.name)
    END
ORDER BY v.esame, v.data_ms DESC;

CREATE VIEW v_health_journal_detail AS
SELECT
    j.id AS source_id,
    v.data,
    v.data_ms,
    j.encounter_type_it AS tipo,
    j.department_it AS reparto,
    j.facility_it AS struttura,
    j.clinician_name AS clinico,
    j.clinician_role_it AS ruolo,
    COALESCE(j.title_it, j.note_type_it) AS titolo,
    j.text_it AS nota,
    s.snapshot_it AS commento_ai,
    s.uncertainties_it AS incertezze_ai,
    j.original_text_da AS originale_da
FROM medical_journal_entries AS j
LEFT JOIN medical_journal_snapshots AS s ON s.entry_id = j.id
LEFT JOIN v_medical_journal AS v
    ON v.data_ms = COALESCE(j.encounter_epoch_ms, j.authored_epoch_ms)
   AND v.titolo = COALESCE(j.title_it, j.note_type_it)
ORDER BY v.data_ms DESC;

CREATE VIEW v_health_samples AS
SELECT
    s.id AS sample_id,
    CASE strftime(
        '%w',
        datetime(
            s.collection_epoch_ms / 1000.0,
            'unixepoch',
            printf('%+d minutes', s.utc_offset_min)
        )
    )
        WHEN '0' THEN 'dom'
        WHEN '1' THEN 'lun'
        WHEN '2' THEN 'mar'
        WHEN '3' THEN 'mer'
        WHEN '4' THEN 'gio'
        WHEN '5' THEN 'ven'
        WHEN '6' THEN 'sab'
    END
        || ' ' || CAST(strftime(
            '%d',
            datetime(
                s.collection_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', s.utc_offset_min)
            )
        ) AS INTEGER)
        || '-' || CAST(strftime(
            '%m',
            datetime(
                s.collection_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', s.utc_offset_min)
            )
        ) AS INTEGER)
        || '-' || substr(strftime(
            '%Y',
            datetime(
                s.collection_epoch_ms / 1000.0,
                'unixepoch',
                printf('%+d minutes', s.utc_offset_min)
            )
        ), 3, 2)
        AS data,
    s.collection_epoch_ms AS data_ms,
    CASE mat.name
        WHEN 'Blod' THEN 'Sangue'
        WHEN 'Urin' THEN 'Urina'
        WHEN 'Podning' THEN 'Tampone'
        ELSE mat.name
    END AS tipo,
    COUNT(m.id) AS test_totali,
    SUM(CASE WHEN m.outcome_id IS NOT NULL THEN 1 ELSE 0 END) AS test_annullati,
    SUM(CASE WHEN m.flag IN ('high', 'low') THEN 1 ELSE 0 END) AS fuori_range,
    (
        SELECT sc.comment_it
        FROM sample_comments AS sc
        WHERE sc.sample_id = s.id
        ORDER BY sc.recorded_epoch_ms DESC, sc.id DESC
        LIMIT 1
    ) AS commento
FROM samples AS s
LEFT JOIN materials AS mat ON mat.id = s.material_id
LEFT JOIN test_events AS te ON te.sample_id = s.id
LEFT JOIN measurements AS m ON m.test_event_id = te.id
GROUP BY
    s.id,
    s.collection_epoch_ms,
    s.utc_offset_min,
    mat.name
ORDER BY s.collection_epoch_ms DESC, s.id DESC;

CREATE VIEW v_health_summary AS
SELECT
    sample_id,
    data,
    data_ms,
    tipo,
    test_totali,
    (test_totali - test_annullati) AS test_completati,
    test_annullati,
    fuori_range,
    commento AS commento_gp
FROM v_health_samples
ORDER BY data_ms DESC, sample_id DESC;

CREATE VIEW v_health_cancelled_tests AS
SELECT
    v.data,
    v.data_ms,
    te.sample_id,
    v.categoria,
    v.esame,
    ro.id AS outcome_id,
    ro.code AS outcome_code,
    ro.source_label AS etichetta_origine,
    ro.display_it AS esito,
    ro.description_it AS descrizione
FROM measurements AS m
JOIN test_events AS te ON te.id = m.test_event_id
JOIN result_outcomes AS ro ON ro.id = m.outcome_id
JOIN analyses AS a ON a.id = m.analysis_id
JOIN examinations AS e ON e.id = te.examination_id
JOIN v_all_health_data AS v
    ON v.data_ms = te.event_epoch_ms
   AND v.esame = CASE
        WHEN a.name = 'Chlamydia trachomatis (TMA)' THEN 'Chlamydia'
        WHEN a.name = 'Neisseria gonorrhoeae (TMA)' THEN 'Gonorrea'
        WHEN e.name = 'Hæmoglobin;B' THEN 'Emoglobina'
        WHEN e.name = 'Leukocytter;B' THEN 'Leucociti'
        WHEN e.name = 'Trombocytter;B' THEN 'Piastrine'
        WHEN e.name = 'Vitamin B12;P' THEN 'Vitamina B12'
        WHEN e.name = 'Albumin;P' THEN 'Albumina'
        WHEN e.name = 'Natrium;P' THEN 'Sodio'
        WHEN e.name = 'eGFR /1,73m² (CKD-EPI)' THEN 'eGFR'
        WHEN e.name = 'Alanintransaminase [ALAT];P' THEN 'ALT'
        WHEN e.name = 'Amylase, pancreastype;P' THEN 'Amilasi pancreatica'
        WHEN e.name = 'Basisk fosfatase;P' THEN 'Fosfatasi alcalina'
        WHEN e.name = 'Thyrotropin [TSH];P' THEN 'TSH'
        WHEN e.name = 'C-reaktivt protein [CRP];P' THEN 'CRP'
        WHEN e.name = 'Kreatinin;P' THEN 'Creatinina'
        WHEN e.name = 'Koagulationsfaktor II+VII+X [INR];P' THEN 'INR'
        WHEN e.name = 'gamma-Glutamyltransferase;P' THEN 'GGT'
        WHEN e.name = 'Ferritin;P' THEN 'Ferritina'
        ELSE COALESCE(a.name, e.name)
    END
WHERE m.outcome_id IS NOT NULL
ORDER BY v.data_ms DESC, v.categoria, v.esame;

CREATE VIEW v_health_snapshot_evidence AS
SELECT
    s.entry_id AS journal_source_id,
    'measurement' AS evidence_kind,
    m.id AS evidence_id,
    l.relevance_it AS rilevanza
FROM medical_journal_snapshot_measurements AS l
JOIN medical_journal_snapshots AS s ON s.id = l.snapshot_id
JOIN measurements AS m ON m.id = l.measurement_id
UNION ALL
SELECT
    s.entry_id AS journal_source_id,
    'journal' AS evidence_kind,
    l.related_entry_id AS evidence_id,
    l.relevance_it AS rilevanza
FROM medical_journal_snapshot_entries AS l
JOIN medical_journal_snapshots AS s ON s.id = l.snapshot_id;

INSERT INTO metadata (key, value) VALUES
  ('schema_version', '11'),
  ('canonical_format', 'normalized SQLite'),
  ('consumer_contract_version', '2');
