# AlpaCam contributor instructions

- Write repository-facing documentation and UI text in English.
- Keep server names, addresses, live logs, SQLite databases, credentials and real local configuration outside Git. Use reserved example domains and test addresses in tracked fixtures.
- Maintain a single unprivileged web process and read-only HTTP endpoints. Keep privileged data collection optional and isolated from the web process.
- Keep runtime assets local. Network probes must be explicitly configured and restricted to local numeric addresses.
- Reuse the collector scheduler and SQLite store for new measurements. Include the source, unit, retention behavior, missing-value handling and known limitations in METRICS.md.
- Use uv for Python and Bun for the frontend. Run Ruff lint and format, ty, and pytest. Run frontend lint, TypeScript and the Vite build for UI changes.
