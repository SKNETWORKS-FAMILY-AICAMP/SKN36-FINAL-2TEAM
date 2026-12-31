-- #200 Preserve the original user-supplied schedule independently of next_at.
ALTER TABLE life.notification_rules ADD COLUMN scheduled_at timestamptz;
UPDATE life.notification_rules
SET scheduled_at = next_at + make_interval(days => lead_days)
WHERE next_at IS NOT NULL;
