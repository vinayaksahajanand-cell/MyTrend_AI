# Template seed (what a fresh clone lists)

`registry.json` and `catalog.json` are the exact pair the developer's localhost lists (21 templates). The videos they point to are committed under `templates/` (`templates/source/...`, `templates/uploads/<id>/<sha256>.mp4`), and each file's SHA-256 is recorded in the registry and was verified when this seed was made. `web/test/seed_templates.test.ts` checks that every file exists and every template is listed.

Use it for a deployment or a local run of the API:
```
TEMPLATE_REGISTRY_PATH=<repo>/deploy/templates_seed/registry.json
CATALOG_PATH=<repo>/deploy/templates_seed/catalog.json
TEMPLATE_FILES_ROOT=<repo>/templates
```
Notes
* These are private test footage, not licensed templates (owner decision: pushed regardless of licence).
* Production (`NODE_ENV=production`) is strict: a catalogue entry needs an `https://` `preview_url`. The seed has none, so in production the previews must be hosted (DigitalOcean Spaces/CDN) and added to `catalog.json`; until then, run the API non-strict (`CATALOG_STRICT` unset, not production).
* The Serverless worker does not read this folder: it loads templates from the Space (`TEMPLATES_SOURCE=storage`, pinned by `TEMPLATES_REGISTRY_SHA256`). Publishing there is `scripts/publish_template.py`.
* This seed is a snapshot. When templates change in the admin, copy `out/dev_admin/local_api/{registry,catalog}.json` here again and add any new `templates/uploads/` files.
