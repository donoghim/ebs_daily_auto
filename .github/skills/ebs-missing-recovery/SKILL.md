---
name: ebs-missing-recovery
description: Recover missing EBS daily broadcasts for a requested KST date range, then verify local and Google Drive results without overwriting conflicting files.
---

# EBS Missing Broadcast Recovery

Use this skill for requests to find, download, or upload missing EBS morning
broadcasts in this repository.

## Interpret the request

- Treat `YYMMDD` or `YYYYMMDD` as a KST date. For example, `260701` means
  `2026-07-01`.
- Include start and end dates. Do not silently substitute the current date.
- Sunday is excluded. Monday through Saturday contain three programs:
  `스타트`, `이지`, and `파워`.
- Distinguish the requested scope:
  - `list`/`목록`: create the missing CSV only.
  - `download`/`다운로드`: also recover files locally.
  - `upload`/`업로드` or `Drive까지`: also upload verified local files.
- A date range by itself is not permission to download or upload. Ask for the
  intended scope if it is not explicit. Never treat a plan approval as
  permission to perform the next stage.

## Protect credentials

- Load credentials from `.env` through `ebs_common.py`.
- Never print or copy values for `GCP_CLIENT_ID`, `GCP_CLIENT_SECRET`,
  `GCP_REFRESH_TOKEN`, `GDRIVE_FOLDER_ID`, `EBS_USERNAME`, or
  `EBS_PASSWORD`.
- Verify only that required names exist. Confirm `.env` is ignored by Git.
- Never place credentials in CSV, logs, documentation, tests, or skill files.
- Stop for user action when EBS login, MFA, CAPTCHA, or a Google OAuth consent
  step is required. Do not guess passwords or bypass authorization.

## Preflight

1. Use the repository root as the working directory.
2. Confirm `.env` contains the variables required by the authorized scope
   without displaying their values.
3. Run the focused tests:

```powershell
python -m unittest test_create_missing_list.py test_recover_missing.py
```

4. Use a new CSV filename. Never overwrite an existing result; for example:
   `missing_20260701_20260717.csv`.
5. Google Drive listing requires `drive`, `drive.readonly`, or a complete
   metadata-read scope. `drive.file` alone cannot list files created by another
   authorization. Stop and report that distinction instead of producing an
   incomplete missing list.

## Stage 1: Create the missing list

Run:

```powershell
python 01_create_missing_list.py `
  --start 2026-07-01 `
  --end 2026-07-17 `
  --output .\missing_20260701_20260717.csv
```

Inspect the CSV row count and dates before recovery. The CSV must use the exact
columns and filenames expected by `ebs_common.PROGRAMS`.

## Stage 2: Recover the listed broadcasts

Only after explicit download permission:

```powershell
python 02_recover_missing.py `
  .\missing_20260701_20260717.csv `
  --output .\ebs-audio
```

Only after explicit upload permission, add `--upload`.

The recovery implementation must preserve these invariants:

- The episode link comes from
  `a[href*="/auschool/sub/replay"][href*="lectId="]`.
- A PDF or attachment link such as `/auschool/download/atchfile` is not an
  episode.
- The full audio URL must match the requested date and `070000`, `072000`, or
  `074000`; reject preview URLs such as `end=180`.
- Validate each audio file by size and MP4 `ftyp` signature.
- Reuse a valid existing local file. Do not overwrite or silently replace an
  invalid existing file.
- Download to a temporary `.part` file and publish only after validation.

## Drive upload safety

- Before upload, find files by exact name in the destination folder.
- If a same-name file has the same MD5, treat it as already complete.
- If a same-name file has a different or unverifiable checksum, fail and do
  not overwrite it.
- Verify uploaded name, size, and MD5 before reporting success.
- Do not upload failed or unvalidated local files.

## Final verification

Do not report completion from log lines alone. Verify:

1. The exact expected set has one local file per CSV row after download.
2. Every expected filename exists in the Drive destination after upload.
3. The summary reports success and failure counts.
4. The final missing-list check yields zero target misses.
5. `.env` remains ignored and no secret appears in Git status or diffs.

Report concise counts, the CSV path, local output path, failures if any, and
whether Drive verification reached 100%.

## Failure handling

- Preserve completed valid files and stop only the affected item when practical.
- Surface the exact item and reason. Do not convert errors into successful
  counts or silently skip them.
- If the failure can be caused by EBS archive markup, compare a successful and
  failed replay page before changing selectors.
- Add a focused regression test for a markup or parsing change, then rerun the
  focused suite before retrying recovery.
