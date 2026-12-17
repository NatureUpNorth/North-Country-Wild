CREATE TABLE "devices"(
    "device_id" TEXT NOT NULL,
    "brand" TEXT NULL,
    "model" TEXT NULL
);
ALTER TABLE
    "devices" ADD PRIMARY KEY("device_id");
CREATE TABLE "animal_species"(
    "animal_common_name_code" TEXT NOT NULL,
    "animal_subspecies_name" TEXT NULL,
    "animal_species_name" TEXT NOT NULL,
    "animal_genus_name" TEXT NOT NULL,
    "animal_family_name" TEXT NOT NULL,
    "animal_order_name" TEXT NOT NULL
);
ALTER TABLE
    "animal_species" ADD PRIMARY KEY("animal_common_name_code");
CREATE TABLE "capture_events"(
    "capture_event_id" TEXT NOT NULL,
    "interval_threshold" TEXT NOT NULL
);
ALTER TABLE
    "capture_events" ADD PRIMARY KEY("capture_event_id");
CREATE TABLE "sd_cards"(
    "sd_card_id" TEXT NOT NULL,
    "model" TEXT NULL,
    "transfer_rate" TEXT NULL,
    "memory_capacity" TEXT NULL
);
ALTER TABLE
    "sd_cards" ADD PRIMARY KEY("sd_card_id");
CREATE TABLE "project_deployments"(
    "project_id" TEXT NOT NULL,
    "deployment_id" TEXT NOT NULL
);
ALTER TABLE
    "project_deployments" ADD PRIMARY KEY("project_id", "deployment_id");
CREATE TABLE "images"(
    "image_id" TEXT NOT NULL,
    "capture_event_id" TEXT NULL,
    "camera_id" TEXT NULL,
    "sd_card_id" TEXT NULL,
    "deployment_id" TEXT NULL,
    -- Local wall-clock time from camera EXIF (no timezone; cameras don't track DST)
    "timestamp" TIMESTAMP(0) WITHOUT TIME ZONE NOT NULL
);
ALTER TABLE
    "images" ADD PRIMARY KEY("image_id");
CREATE TABLE "deployments"(
    -- deployment_number from the camera deployments Google Sheet
    "deployment_id" TEXT NOT NULL,
    "deployer_names" TEXT NULL,
    "latitude" DECIMAL(9, 6) NULL,
    "longitude" DECIMAL(9, 6) NULL,
    "site" TEXT NULL,
    -- Raw free text from the sheet; protocol_id/tree_species_id get filled once lookup tables exist
    "protocol" TEXT NULL,
    "protocol_id" TEXT NULL,
    "deployment_date" DATE NOT NULL,
    -- Local wall-clock times (no timezone); NULL when not recorded in the field
    "deployment_time" TIMESTAMP(0) WITHOUT TIME ZONE NULL,
    "collection_date" DATE NULL,
    "collection_time" TIMESTAMP(0) WITHOUT TIME ZONE NULL,
    "last_use_date" DATE NULL,
    "device_type" TEXT NOT NULL,
    "device_id" TEXT NOT NULL,
    "sd_card_id" TEXT NOT NULL,
    "media_type" TEXT NOT NULL,
    "battery_percent_start" DECIMAL(8, 2) NULL,
    "battery_percent_end" DECIMAL(8, 2) NULL,
    "device_worked_at_collection" BOOLEAN NULL,
    "tree_species" TEXT NULL,
    "tree_species_id" TEXT NULL,
    "deployment_notes" TEXT NULL,
    "flag" TEXT NULL,
    "flag_notes" TEXT NULL
);
ALTER TABLE
    "deployments" ADD PRIMARY KEY("deployment_id");
COMMENT
ON COLUMN
    "deployments"."collection_date" IS 'NULL while the device is still deployed.';
COMMENT
ON COLUMN
    "deployments"."last_use_date" IS 'The date when the camera stopped taking "effective" pictures. For example, if bear knocks camera before collection, the effective number of trap nights is less than deployment - collection.';
CREATE TABLE "projects"(
    "project_id" TEXT NOT NULL,
    "project_name" TEXT NOT NULL,
    "description" TEXT NULL,
    "objectives" TEXT NULL,
    "start_date" TEXT NULL,
    "end_date" TEXT NULL
);
ALTER TABLE
    "projects" ADD PRIMARY KEY("project_id");
CREATE TABLE "tree_species"(
    "tree_species_id" TEXT NOT NULL,
    "tree_species_name" TEXT NOT NULL,
    "tree_genus_name" TEXT NOT NULL,
    "tree_family_name" TEXT NOT NULL,
    "tree_common_name" TEXT NOT NULL
);
ALTER TABLE
    "tree_species" ADD PRIMARY KEY("tree_species_id");
CREATE TABLE "protocols"(
    "protocol_id" TEXT NOT NULL,
    "camera_setup" TEXT NOT NULL,
    "details" TEXT NULL
);
ALTER TABLE
    "protocols" ADD PRIMARY KEY("protocol_id");
ALTER TABLE
    "deployments" ADD CONSTRAINT "deployments_device_id_foreign" FOREIGN KEY("device_id") REFERENCES "devices"("device_id");
ALTER TABLE
    "project_deployments" ADD CONSTRAINT "project_deployments_deployment_id_foreign" FOREIGN KEY("deployment_id") REFERENCES "deployments"("deployment_id");
ALTER TABLE
    "project_deployments" ADD CONSTRAINT "project_deployments_project_id_foreign" FOREIGN KEY("project_id") REFERENCES "projects"("project_id");
ALTER TABLE
    "deployments" ADD CONSTRAINT "deployments_sd_card_id_foreign" FOREIGN KEY("sd_card_id") REFERENCES "sd_cards"("sd_card_id");
ALTER TABLE
    "deployments" ADD CONSTRAINT "deployments_tree_species_id_foreign" FOREIGN KEY("tree_species_id") REFERENCES "tree_species"("tree_species_id");
ALTER TABLE
    "deployments" ADD CONSTRAINT "deployments_protocol_id_foreign" FOREIGN KEY("protocol_id") REFERENCES "protocols"("protocol_id");
ALTER TABLE
    "images" ADD CONSTRAINT "images_sd_card_id_foreign" FOREIGN KEY("sd_card_id") REFERENCES "sd_cards"("sd_card_id");
ALTER TABLE
    "images" ADD CONSTRAINT "images_deployment_id_foreign" FOREIGN KEY("deployment_id") REFERENCES "deployments"("deployment_id");

-- ---------------------------------------------------------------------------
-- Classifications
--   zooniverse_*         raw volunteer classifications (from the Zooniverse export)
--   ml_*                 model outputs (MegaDetector, SpeciesNet, future models)
--   final_classifications  the final call per subject after review
-- ---------------------------------------------------------------------------

-- One Zooniverse subject = the set of (usually 3) images shown to volunteers together.
-- Just the ID: it anchors the foreign keys from subject images, classifications, and
-- final_classifications. (Manifest metadata isn't stored; it's in every Zooniverse export.)
CREATE TABLE "zooniverse_subjects"(
    "subject_id" BIGINT NOT NULL
);
ALTER TABLE
    "zooniverse_subjects" ADD PRIMARY KEY("subject_id");

-- One row per image (frame) in a subject; subjects can have any number of images
CREATE TABLE "zooniverse_subject_images"(
    "subject_id" BIGINT NOT NULL,
    -- Position within the subject (Image1 -> 1, Image2 -> 2, ...)
    "frame" SMALLINT NOT NULL,
    -- Filename exactly as uploaded to Zooniverse (older subjects use legacy naming)
    "image_filename" TEXT NOT NULL,
    -- Filled in when the filename matches a row in images
    "image_id" TEXT NULL
);
ALTER TABLE
    "zooniverse_subject_images" ADD PRIMARY KEY("subject_id", "frame");
CREATE INDEX "zooniverse_subject_images_image_id_index" ON "zooniverse_subject_images"("image_id");

-- One row per volunteer submission. Volunteer names/IPs are never stored.
CREATE TABLE "zooniverse_classifications"(
    "classification_id" BIGINT NOT NULL,
    "subject_id" BIGINT NOT NULL,
    "workflow_id" BIGINT NOT NULL,
    "workflow_name" TEXT NULL,
    "workflow_version" TEXT NULL,
    -- Pseudonymous Zooniverse user id; NULL for anonymous volunteers
    "user_id" BIGINT NULL,
    "created_at" TIMESTAMP(0) WITH TIME ZONE NOT NULL,
    "started_at" TIMESTAMP(3) WITH TIME ZONE NULL,
    "finished_at" TIMESTAMP(3) WITH TIME ZONE NULL,
    "gold_standard" BOOLEAN NULL,
    "expert" BOOLEAN NULL,
    "loaded_at" TIMESTAMP(0) WITH TIME ZONE NOT NULL DEFAULT now()
);
ALTER TABLE
    "zooniverse_classifications" ADD PRIMARY KEY("classification_id");
CREATE INDEX "zooniverse_classifications_subject_workflow_idx" ON "zooniverse_classifications"("subject_id", "workflow_id");

-- Parsed annotations: one row per species choice (survey task) or per question answer
CREATE TABLE "zooniverse_annotations"(
    "classification_id" BIGINT NOT NULL,
    "annotation_index" SMALLINT NOT NULL,
    "task_id" TEXT NOT NULL,
    -- 'survey' (one row per species choice) or 'answer' (single-value question/text task)
    "task_type" TEXT NOT NULL,
    -- Survey: species code chosen (raw; usually matches animal_species, not enforced).
    -- NULL choice on a survey row = volunteer submitted without selecting any species.
    "choice" TEXT NULL,
    "how_many" TEXT NULL,
    "behaviors" TEXT[] NULL,
    "young_present" BOOLEAN NULL,
    "antlers_present" BOOLEAN NULL,
    "snow_depth" TEXT NULL,
    "precipitation" BOOLEAN NULL,
    -- All survey sub-answers as submitted (includes human-specific questions)
    "answers" JSONB NULL,
    -- Answer tasks: raw answer text, plus the normalized "is there an animal?" answer:
    -- 'yes_any' (old "human or other animal" wording), 'yes_animal', 'yes_human', 'no', 'unsure'
    "answer_text" TEXT NULL,
    "presence" TEXT NULL
);
ALTER TABLE
    "zooniverse_annotations" ADD PRIMARY KEY("classification_id", "annotation_index");
CREATE INDEX "zooniverse_annotations_choice_idx" ON "zooniverse_annotations"("choice");

-- One row per model run over a batch of images. New models/versions = new runs,
-- so swapping algorithms doesn't change the schema.
CREATE TABLE "ml_runs"(
    "ml_run_id" BIGSERIAL NOT NULL,
    "model_name" TEXT NOT NULL,
    "model_version" TEXT NOT NULL,
    "run_at" TIMESTAMP(0) WITH TIME ZONE NULL,
    "parameters" JSONB NULL,
    "source_file" TEXT NULL,
    "notes" TEXT NULL
);
ALTER TABLE
    "ml_runs" ADD PRIMARY KEY("ml_run_id");

-- Object detections (e.g. MegaDetector): bounding boxes are normalized 0-1
CREATE TABLE "ml_detections"(
    "ml_run_id" BIGINT NOT NULL,
    "image_id" TEXT NOT NULL,
    "detection_index" SMALLINT NOT NULL,
    "category" TEXT NOT NULL,
    "confidence" REAL NOT NULL,
    "bbox_x" REAL NULL,
    "bbox_y" REAL NULL,
    "bbox_width" REAL NULL,
    "bbox_height" REAL NULL
);
ALTER TABLE
    "ml_detections" ADD PRIMARY KEY("ml_run_id", "image_id", "detection_index");

-- Image-level species predictions (e.g. SpeciesNet), ranked; rank 1 = top prediction
CREATE TABLE "ml_classifications"(
    "ml_run_id" BIGINT NOT NULL,
    "image_id" TEXT NOT NULL,
    "rank" SMALLINT NOT NULL,
    -- Raw model label (e.g. SpeciesNet taxonomy string)
    "label" TEXT NOT NULL,
    -- Mapped species code, when the label maps cleanly
    "animal_common_name_code" TEXT NULL,
    "confidence" REAL NOT NULL,
    -- TRUE for the model's final/ensemble prediction
    "is_prediction" BOOLEAN NOT NULL DEFAULT FALSE
);
ALTER TABLE
    "ml_classifications" ADD PRIMARY KEY("ml_run_id", "image_id", "rank");

-- The final call per subject (and species) after review
CREATE TABLE "final_classifications"(
    "subject_id" BIGINT NOT NULL,
    "animal_common_name_code" TEXT NOT NULL,
    "count" INTEGER NULL,
    "behaviors" TEXT[] NULL,
    "young_present" BOOLEAN NULL,
    "antlers_present" BOOLEAN NULL,
    "snow_depth" TEXT NULL,
    "precipitation" BOOLEAN NULL,
    -- How the call was made: 'zooniverse_consensus', 'ml', 'manual_review', 'legacy'
    "source" TEXT NOT NULL,
    "reviewed_by" TEXT NULL,
    "reviewed_at" TIMESTAMP(0) WITH TIME ZONE NULL,
    "notes" TEXT NULL
);
ALTER TABLE
    "final_classifications" ADD PRIMARY KEY("subject_id", "animal_common_name_code");

ALTER TABLE
    "zooniverse_subject_images" ADD CONSTRAINT "zooniverse_subject_images_subject_id_foreign" FOREIGN KEY("subject_id") REFERENCES "zooniverse_subjects"("subject_id");
ALTER TABLE
    "zooniverse_subject_images" ADD CONSTRAINT "zooniverse_subject_images_image_id_foreign" FOREIGN KEY("image_id") REFERENCES "images"("image_id");
ALTER TABLE
    "zooniverse_classifications" ADD CONSTRAINT "zooniverse_classifications_subject_id_foreign" FOREIGN KEY("subject_id") REFERENCES "zooniverse_subjects"("subject_id");
ALTER TABLE
    "zooniverse_annotations" ADD CONSTRAINT "zooniverse_annotations_classification_id_foreign" FOREIGN KEY("classification_id") REFERENCES "zooniverse_classifications"("classification_id");
ALTER TABLE
    "ml_detections" ADD CONSTRAINT "ml_detections_ml_run_id_foreign" FOREIGN KEY("ml_run_id") REFERENCES "ml_runs"("ml_run_id");
ALTER TABLE
    "ml_detections" ADD CONSTRAINT "ml_detections_image_id_foreign" FOREIGN KEY("image_id") REFERENCES "images"("image_id");
ALTER TABLE
    "ml_classifications" ADD CONSTRAINT "ml_classifications_ml_run_id_foreign" FOREIGN KEY("ml_run_id") REFERENCES "ml_runs"("ml_run_id");
ALTER TABLE
    "ml_classifications" ADD CONSTRAINT "ml_classifications_image_id_foreign" FOREIGN KEY("image_id") REFERENCES "images"("image_id");
ALTER TABLE
    "ml_classifications" ADD CONSTRAINT "ml_classifications_animal_common_name_code_foreign" FOREIGN KEY("animal_common_name_code") REFERENCES "animal_species"("animal_common_name_code");
ALTER TABLE
    "final_classifications" ADD CONSTRAINT "final_classifications_subject_id_foreign" FOREIGN KEY("subject_id") REFERENCES "zooniverse_subjects"("subject_id");
ALTER TABLE
    "final_classifications" ADD CONSTRAINT "final_classifications_animal_common_name_code_foreign" FOREIGN KEY("animal_common_name_code") REFERENCES "animal_species"("animal_common_name_code");
