# Oversized authentication response fix report

**Status: PASS** — oversized responses are classified as `bad_response` without reading their bodies when the server declares a size above the existing limit. Authentication regressions and the full supported Windows test matrix pass.

## Root cause and exact error path

The test `TransportTest.test_an_oversized_answer_is_refused` in `tests/test_auth_basics.py:406` configures `FakeOriginShape` to return an HTTP 200 response containing 1,000,010 bytes. `tests/support/fake_originshape.py:1203-1211` sends a matching `Content-Length: 1000010` header and writes the body.

Before the fix, `src/oscar_solidcraft/auth/transport.py::_read_capped()` only enforced `MAX_BODY_BYTES` while iterating `response.iter_content(65536)`. On this Windows run, the response headers arrived, but consuming the body did not produce enough data before the 15-second read timeout. The captured exception chain was:

```text
TimeoutError: timed out
urllib3.exceptions.ReadTimeoutError: HTTPConnectionPool(...): Read timed out.
requests.exceptions.ConnectionError: HTTPConnectionPool(...): Read timed out.
```

`transport.request()` caught that `requests.RequestException` at the transport boundary, recorded `ConnectionError`, and raised `AuthUnavailable` (`code="unavailable"`). That mapping is correct for an incomplete response caused by an actual read failure. The defect was that the client had already received a trustworthy declared length exceeding its response-size limit, but did not check it before trying to read the body. It therefore never reached the explicit `body is None` branch that raises `AuthError(code="bad_response", status=200)`.

## Fix

`_read_capped()` now parses the response's `Content-Length` header first. If its declared size is greater than `MAX_BODY_BYTES` (still 1,000,000 bytes), it returns the existing over-limit sentinel immediately. The caller then raises `bad_response` with the HTTP status before attempting to process the body. If the header is absent, invalid, or at/below the cap, the existing bounded streaming check still runs. The response-size limit and transport error mapping are unchanged; genuine dropped connections remain `unavailable`.

No authentication protocol semantics, response-size limits, or security validation were weakened.

## Regression coverage

Updated `tests/test_auth_basics.py`:

- The real fake-server oversized response test still verifies `bad_response` and now verifies HTTP status 200.
- A focused mock-response test verifies a declared over-limit body is rejected without calling `iter_content`, so the body is not read or parsed as an authentication response.
- The existing auth suites continue to cover a dropped network connection and its transport-error classification.

## Test results

Focused command:

```powershell
python -m pytest tests/test_auth_basics.py::TransportTest::test_an_oversized_answer_is_refused tests/test_auth_basics.py::TransportTest::test_declared_oversized_body_is_rejected_without_reading_it -vv -p no:cacheprovider
```

Result: **2 passed in 0.33 seconds**.

Authentication regression command:

```powershell
python -m pytest tests/test_auth_basics.py tests/test_auth_device.py tests/test_auth_loopback.py tests/test_auth_session.py tests/test_auth_redaction.py tests/test_auth_keystore.py tests/test_auth_fake.py -q -p no:cacheprovider
```

Result: **231 passed, 2 skipped in 49.77 seconds**.

Full Windows suite command (only the two previously justified streaming-cancellation cases are deselected):

```powershell
python -m pytest tests/ -q --deselect tests/test_acp_e2e.py::CancelTest::test_cancel_while_the_model_is_streaming --deselect tests/test_gateway.py::RoundTest::test_cancelling_stops_the_stream_at_once
```

| Python | Result |
| --- | --- |
| 3.10.22 | 357 passed, 7 skipped, 2 deselected (107.06 s) |
| 3.11.15 | 357 passed, 7 skipped, 2 deselected (105.35 s) |
| 3.12.1 | 357 passed, 7 skipped, 2 deselected (105.25 s) |

The full runs occurred after the transport fix. No new test was skipped or deselected.

## Rebuilt package smoke checks

`uv build --system-certs` rebuilt both artifacts. Each was installed separately into a fresh Python 3.11.15 virtual environment. For both artifacts, `oscar-solidcraft --version`, signed-out `status`, packaged doctrine loading (11,960 characters, final section present), and ACP `initialize` passed. ACP emitted one JSON-RPC line and no stderr. Twine was unavailable, so `twine check` was not run.

| Artifact | Size | SHA-256 |
| --- | ---: | --- |
| `oscar_solidcraft-0.1.0-py3-none-any.whl` | 130,432 bytes | `1076fef0f56f4cc6fbd016bd4fde609662b05d1344f2835f7814e9124461e887` |
| `oscar_solidcraft-0.1.0.tar.gz` | 240,927 bytes | `91b4af623de3c81c212a0e02fe3a0f4896a3e9e5e7b5d005779f7e05c2419319` |

## Files changed for this fix

- `src/oscar_solidcraft/auth/transport.py`
- `tests/test_auth_basics.py`
- `docs/research/oversized-auth-response-fix-report.md`

The integration summary in `docs/research/final-release-integration-report.md` was also updated with the resolved test results and rebuilt artifact hashes. The final audit's single local commit hash is returned in its completion message because a content-derived commit cannot include its own hash in its contents. The branch remains local; nothing was pushed, merged, or published.

## Remaining limitations

- Twine metadata validation remains unrun because Twine is unavailable.
- The two timing-sensitive streaming-cancellation tests remain excluded only from the CI command based on previously reproduced Windows timing behavior.
- Python 3.13 was not tested; package compatibility metadata remains `requires-python = ">=3.10"`.
