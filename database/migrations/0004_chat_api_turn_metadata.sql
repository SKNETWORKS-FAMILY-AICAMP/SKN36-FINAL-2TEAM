-- #200 Preserve idempotency proof and validated assistant response metadata for a native chat turn.
ALTER TABLE chat.messages
 ADD COLUMN api_request_digest text CHECK (api_request_digest ~ '^[0-9a-f]{64}$'),
 ADD COLUMN api_assistant_metadata jsonb CHECK (jsonb_typeof(api_assistant_metadata) = 'object'),
 ADD COLUMN api_needs_clarification boolean;
