-- Destructive rollback: only use on isolated feyes_vision_dev after confirming no dependent runs.
BEGIN;
DROP TABLE IF EXISTS inference_artifact;
DROP TABLE IF EXISTS inference_item;
DROP TABLE IF EXISTS inference_run;
DROP TABLE IF EXISTS model_artifact;
COMMIT;
