# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased] — 2.0.0

### Changed (breaking)
- Full rewrite. The integration domain is now `two_n` (was `twon_intercom`):
  remove the old integration, then add the new one. A migration guide for
  entities, actions and automations will ship with 2.0.0.

### Removed
- YAML configuration.
- `display_text` action (not supported by the 2N HTTP API).
