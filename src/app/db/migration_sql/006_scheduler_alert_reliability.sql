ALTER TABLE scheduled_jobs ADD COLUMN runtime_id VARCHAR;
ALTER TABLE scheduled_jobs ADD COLUMN conversation_id VARCHAR;
ALTER TABLE scheduled_jobs ADD COLUMN operation_id VARCHAR;
ALTER TABLE alerts ADD COLUMN is_read BOOLEAN NOT NULL DEFAULT 0;
UPDATE alerts SET is_read = 1 WHERE status IN ('resolved', 'ignored');
