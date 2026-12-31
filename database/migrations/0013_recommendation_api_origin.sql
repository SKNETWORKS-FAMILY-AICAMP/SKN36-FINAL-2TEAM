ALTER TABLE reco.runs
    ADD COLUMN api_created boolean NOT NULL DEFAULT false,
    ADD COLUMN api_requested_weight_id uuid;
