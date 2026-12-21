# infra/release

Data files read by `scripts/release/release_check.py` (the offline release gate). Names and paths only, no secrets.

* `known_tracked_media.txt` - media/model/photo files that were ALREADY tracked on `origin/main` when the gate was introduced (2026-12-21, 62 files, about 500 MB of private test footage in a repository that is readable without credentials, see `notes/pipeline_cleanup_2026-12-21.md`). The gate reports them as a warning and FAILS on any NEW tracked media file. Do not add to this list to get a release through; removing files from it needs the owner's decision (it is a history/privacy question, not a code one).
* `deny_paths.txt` - folders that belong to experiments or benchmark sessions and must never be part of a release tree.
