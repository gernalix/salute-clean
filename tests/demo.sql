-- Entirely fictitious example. No source records or clinical interpretation.
INSERT INTO categories VALUES (1, 'Demo');
INSERT INTO examinations VALUES (1, 1, 'Synthetic examination');
INSERT INTO analyses VALUES (1, 1, 'Synthetic analysis', 'demo');
INSERT INTO samples (id, collection_epoch_ms, source) VALUES (1, 946684800000, 'synthetic');
INSERT INTO test_events (id, event_epoch_ms, examination_id, sample_id, source)
VALUES (1, 946684800000, 1, 1, 'synthetic');
INSERT INTO measurements (id, test_event_id, analysis_id, numeric_value, unit)
VALUES (1, 1, 1, 1.0, 'demo');
INSERT INTO medical_journal_entries (id, encounter_epoch_ms, text_it, original_text_da, source_system)
VALUES (1, 946684800000, 'Nota dimostrativa', 'Eksempel', 'synthetic');
