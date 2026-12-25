-- FEYES offline inference metadata. Apply only to feyes_vision_dev.
BEGIN;
CREATE TABLE IF NOT EXISTS model_artifact (
  model_artifact_id uuid PRIMARY KEY,
  name text NOT NULL,
  task_type text NOT NULL CHECK (task_type IN ('semantic_segmentation','instance_segmentation','object_detection')),
  source_repository text NOT NULL,
  source_commit text NOT NULL,
  source_license text,
  citation text,
  architecture text NOT NULL,
  checkpoint_uri text,
  checkpoint_sha256 char(64) CHECK (checkpoint_sha256 IS NULL OR checkpoint_sha256 ~ '^[0-9a-f]{64}$'),
  class_map_json jsonb NOT NULL,
  input_contract_json jsonb NOT NULL,
  preprocess_config_json jsonb NOT NULL,
  framework text NOT NULL,
  framework_version text,
  status text NOT NULL CHECK (status IN ('draft','blocked_checkpoint','ready','deprecated')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, source_commit, architecture)
);
CREATE TABLE IF NOT EXISTS inference_run (
  inference_run_id uuid PRIMARY KEY,
  dataset_version_id uuid NOT NULL REFERENCES dataset_version(dataset_version_id),
  model_artifact_id uuid NOT NULL REFERENCES model_artifact(model_artifact_id),
  run_type text NOT NULL CHECK (run_type IN ('baseline','batch','evaluation','dry_run')),
  status text NOT NULL CHECK (status IN ('planned','running','completed','completed_with_errors','failed','cancelled')),
  code_commit text NOT NULL,
  runtime_image_digest text,
  device_identity text,
  device_uuid text,
  config_sha256 char(64) NOT NULL CHECK (config_sha256 ~ '^[0-9a-f]{64}$'),
  config_json jsonb NOT NULL,
  summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  started_at timestamptz,
  completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (dataset_version_id, model_artifact_id, run_type, config_sha256)
);
CREATE TABLE IF NOT EXISTS inference_item (
  inference_item_id uuid PRIMARY KEY,
  inference_run_id uuid NOT NULL REFERENCES inference_run(inference_run_id),
  image_object_sha256 char(64) NOT NULL REFERENCES image_object(sha256),
  status text NOT NULL CHECK (status IN ('pending','running','succeeded','failed','skipped')),
  attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  started_at timestamptz,
  completed_at timestamptz,
  error_code text,
  error_message text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (inference_run_id, image_object_sha256)
);
CREATE TABLE IF NOT EXISTS inference_artifact (
  inference_artifact_id uuid PRIMARY KEY,
  inference_item_id uuid NOT NULL REFERENCES inference_item(inference_item_id),
  artifact_type text NOT NULL CHECK (artifact_type IN ('semantic_mask','probability_map','instance_mask','visualization','raw_logits','proposals_json')),
  uri text NOT NULL,
  sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  media_type text NOT NULL,
  width integer CHECK (width IS NULL OR width > 0),
  height integer CHECK (height IS NULL OR height > 0),
  encoding text,
  metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (inference_item_id, artifact_type),
  UNIQUE (uri)
);
ALTER TABLE model_artifact ADD COLUMN IF NOT EXISTS checkpoint_source_url text;
ALTER TABLE model_artifact ADD COLUMN IF NOT EXISTS checkpoint_verified_at timestamptz;
ALTER TABLE model_artifact ADD COLUMN IF NOT EXISTS checkpoint_verified_by text;
CREATE INDEX IF NOT EXISTS ix_inference_run_status ON inference_run(status, created_at);
CREATE INDEX IF NOT EXISTS ix_inference_item_resume ON inference_item(inference_run_id, status);
CREATE INDEX IF NOT EXISTS ix_inference_artifact_item ON inference_artifact(inference_item_id);
INSERT INTO model_artifact(model_artifact_id,name,task_type,source_repository,source_commit,source_license,citation,architecture,class_map_json,input_contract_json,preprocess_config_json,framework,status)
VALUES ('f2926dd8-7d8c-42c3-9724-3325e00716cf','PCB-Vision RGB U-Net baseline','semantic_segmentation','https://github.com/Elias-Arbash/PCBVision','f2926dd87d8c2c3e9724335e00716c1a47e6fafa','Apache-2.0','https://doi.org/10.1109/JSEN.2024.3380826','UNET(in_channels=3,out_channels=4)',
'{"0":"others","1":"ic","2":"capacitor","3":"connector"}'::jsonb,
'{"channels":3,"color_space":"RGB","candidate_input_size":[640,640]}'::jsonb,
'{"scale":"float32_0_1","mean":null,"std":null,"status":"unverified_pending_author_checkpoint"}'::jsonb,'pytorch','blocked_checkpoint')
ON CONFLICT (name,source_commit,architecture) DO NOTHING;
COMMIT;
