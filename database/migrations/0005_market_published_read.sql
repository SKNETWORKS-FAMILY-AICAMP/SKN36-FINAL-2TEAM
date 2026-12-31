-- #200 Allow the API to read the V08 view gated by active, verified and approved releases.
-- No additional access to raw trade or non-public data is granted.
GRANT SELECT ON core.active_trades TO eh_r3_api;
