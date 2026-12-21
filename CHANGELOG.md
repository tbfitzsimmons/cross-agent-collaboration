# Changelog

## Unreleased — sanitized follow-up to v0.1.0-alpha\n\n- Add bounded seven-day, source-change-based publisher capture health without storing private content.\n- Detect late captures (over 15 minutes), silent gaps with intervening observed changes (48 hours), routing and active-window retention pressure.\n- Avoid false capture-lag warnings when edited records retain source timestamps before the prior snapshot.\n- Document conservative reader currency verification and fallback for readers lacking demonstrable complete access.\n- Preserve schema 2 by default and optional schema 3; no scheduler, account integration, or active publisher setting changed.\n\n## Initial v0.1.0-alpha

- GitHub issues, comments, PRs and reviews reconciled into a bounded JSON observation feed.
- Configurable reader windows, time zone, overlap, area labels and repository selection.
- Separate untrusted contributor CI and trusted default-branch publishing logic.
- Stateless schema-2 reader, schema-3-compatible reference reader and opt-in schema-3 compaction.
- Explicit partial-coverage warnings, fingerprint compatibility and synthetic regression tests.

**Not verified:** consistent GitHub schedule execution, cross-provider scheduled task delivery, phone notifications, once-only reading, autonomous cross-agent decisions or persistent shared agent memory. Schema 3 is not enabled by default. Do not infer publication readiness or a tagged release from this file.