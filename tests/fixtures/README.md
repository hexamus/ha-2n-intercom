# Test fixtures

Real responses captured on 5 December 2026 from a **2N IP Verso, firmware
2.50.2.76.6**, read-only GET requests, with the owner's consent.

Masked values: serial number `54-0000-0000`, MAC `7c-1e-b3-00-00-00` (the
device returns lowercase, dash-separated), `bootUuid` zeros, SIP numbers
`REDACTED`. Structure, keys and types are unchanged.

Device behaviour worth knowing (captured at the same time):

- `GET /api/system/info` is **public**: HTTP 200 without credentials and with a
  wrong password. Credentials must be checked on a protected endpoint
  (`/api/system/status`).
- Protected endpoints answer HTTP 401 with body `error_auth_required.json` and
  **two** `WWW-Authenticate` headers, Basic first, then Digest
  (`qop="auth"`). The realm depends on the rights group of the endpoint, e.g.
  `HTTP API (1/00000001)` for `system/status`, `(2/00000100)` for
  `switch/caps`, `(3/00000020)` for `io/caps`.
- Application errors can come back with HTTP 200 and `"success": false`
  (`error_invalid_path.json`, from `GET /api/audio/caps`, absent on this model).
- `GET /api/camera/snapshot?width=640&height=480` → 200, `image/jpeg`, ~19 kB.
- The `local` SIP account has neither `registrationEnabled` nor `registered`.
