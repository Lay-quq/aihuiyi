-- Enforce one persisted billing record per model-call idempotency key.
-- Empty legacy keys are ignored so older local rows can be backfilled safely.

CREATE UNIQUE INDEX IF NOT EXISTS uq_model_call_idempotency_key
ON model_calls (idempotency_key)
WHERE idempotency_key <> '';
