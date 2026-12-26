# Verification record — release 0.2.0

Verified locally after the source changes in this release:

- `PYTHONPATH=src pytest -q`: **210 passed, 0 failed**.
- Offline test fixture replaces `curl_cffi`; tests do not contact the live site.
- Regression coverage includes catalog pagination link parsing, URL rejection,
  fail-closed account login, HLS feature rejection, stream-token propagation,
  checksum-verified resume, quality-specific history migration, session
  cleanup, disk-space failure handling and retention of an existing completed
  output when a retry is incomplete/cancelled.

Not verified:

- No authenticated request or download was run against the live Khdiamond site.
- No current CDN/player markup compatibility or account entitlement was tested.
- No test establishes support for encrypted HLS, fMP4, byte-range HLS or
  low-latency HLS; those playlist types are intentionally rejected.
- No encrypted credential vault or cross-process queue locking is implemented.
- URL checks block obvious local destinations but do not resolve DNS and cannot
  fully prevent DNS rebinding.

The test result is a local regression result, not a claim of complete security
or guaranteed compatibility with a changing website.
