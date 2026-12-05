# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased] — 2.0.0

### Changed (breaking)
- Full rewrite. The integration domain is now `two_n` (was `twon_intercom`):
  remove the old integration, then add the new one. A migration guide for
  entities, actions and automations will ship with 2.0.0.

### Added
- Configuration from the UI: HTTPS first, HTTP only when HTTPS does not answer,
  Digest or Basic detected automatically; re-authentication, reconfiguration
  and options (polling interval, real-time events, RTSP stream).
- A Repairs warning while a device is only reachable over plain HTTP; the
  integration switches to HTTPS by itself once the device offers it.
- Diagnostics with personal data removed.
- Entities: door opening buttons for monostable switches, restart button,
  switch activity, inputs and tamper, bistable switches, outputs (disabled by
  default), call state, SIP registration, last boot, camera with snapshots
  and optional RTSP stream.
- Real-time events from the device event log: instant updates of inputs,
  outputs, switches and calls; doorbell and access event entities; motion
  sensor; every event fired on the bus as `two_n_event`, with PIN codes and
  keypad digits masked.
- Inputs, tamper contacts and motion sensor start disabled, since nothing
  tells whether something is wired or watched; each is enabled automatically
  on its first activity (input active at setup, state change, motion event).
  Entities disabled by the user are left alone.
- Own 2N HTTP API client, validated on a 2N IP Verso (firmware 2.50.2.76.6).

### Removed
- YAML configuration.
- `display_text` action (not supported by the 2N HTTP API).
