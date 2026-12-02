# YT Insights (YTI) development

Read this file and README.md before changes. Prefer Python.

- Keep calculations, cache, configuration, and interface in this optional plugin.
- Access library data only through negotiated public host services; never open
  the core database or copy credentials. Do not make outbound requests.
- Preserve occurrence identity and unknown evidence. Estimates are content time,
  not measured elapsed viewing time; repeated visits can be resumed sessions.
- Keep runtime configuration, SQLite, logs, and captures out of Git.
- Run Python compilation, local unittest discovery, Ruff, JavaScript syntax
  checks, and git diff --check. UI changes also require live browser QA.
- Use the host's scripts/service.ps1 for lifecycle operations, preserving queue
  intent and verifying readiness. Commit verified changes; push only on request.
