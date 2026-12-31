# Onyx #20684: an empty model reply is not retried

A fix, with tests, for [onyx-dot-app/onyx#20684](https://github.com/onyx-dot-app/onyx/issues/20684).

This is an independent patch. It is not affiliated with, or endorsed by, Onyx. It has not been submitted upstream as a pull request.

Pinned upstream commit: `2394452a696047b90366832ff437d616643e994a`.

## Problem

A provider (reported with Gemini) can end a stream normally with no text and no tool call. The call did not raise, so `LLM_FIRST_CHUNK_MAX_RETRIES` does not apply, and the chat ends with "The selected model returned no final answer".

## Fix

`patch/fix.patch` changes `LitellmLLM.stream_raw` in `backend/onyx/llm/multi_llm.py`:

- Chunks with nothing to show are held until one has text, thinking or a tool call.
- If the stream ends with `finish_reason` `stop` and nothing was passed on, it is retried, within the same limit as the other retries before the first chunk.
- An empty reply that states a finish reason is logged as a warning with that reason.
- On the last attempt the chunks are passed on as before, so the existing error is still raised.

## Run

Needs `git`, `bash`, [`uv`](https://docs.astral.sh/uv/) 0.13.8 or newer, network access and several GB of free space under `$TMPDIR` for Onyx's dependencies.

    ./run.sh [output-directory]

The script fetches upstream at the pinned commit into a temporary directory, runs it with an empty `HOME`, installs from upstream's `uv.lock`, and writes `before.txt` and `after.txt`. `KEEP=1` keeps the temporary directory.

## Results

Run on 31 December 2026 with Python 3.13 on macOS (arm64).

| Step | Result |
|---|---|
| Without the fix: `test_multi_llm.py` and `test_generation_stream.py` | 341 passed |
| Without the fix: the 7 new tests | 4 failed, 3 passed |
| With the fix: the 7 new tests | 7 passed |
| With the fix: `test_multi_llm.py` and `test_generation_stream.py` | 341 passed |

The new tests (`tests/test_empty_stream_retry.py`) use the real LiteLLM Gemini path against a local server that imitates Gemini's streaming endpoint and counts requests. The 3 that pass without the fix check that other replies are not retried.

Also run once outside `run.sh`, with and without the patch:

- `tests/unit/onyx/llm`: the same 2 tests in `test_cost.py` fail both times.
- `tests/unit/onyx/agents` and `tests/unit/onyx/chat`: 1999 passed and 1 test in `test_citation_processor.py` fails, both times.

## Limits

- No real Gemini or Vertex AI request was made, and no full Onyx deployment was run.
- **A reply with thinking only is not retried.** The thinking has already been sent to the user, and a retry would add a second copy.
- A stream that ends without any `finish_reason` is not retried.
- Only streaming calls are covered, not `invoke`.
- The log shows LiteLLM's mapped finish reason. LiteLLM reports `MALFORMED_FUNCTION_CALL` as `stop` on this path and the original value does not reach Onyx, so that part of the issue is not solved here.
- A retried request may be billed again by the provider.
- A transport error after only held chunks is now retried, since nothing had reached the caller.
- A connection that drops in a retried attempt raises an error; one of the tests covers it.

## Licence and attribution

The changed file is outside Onyx's `ee/` directories, so it is under the MIT Expat licence, Copyright (c) 2023-present DanswerAI, Inc. The upstream `LICENSE` is included unchanged. `patch/fix.patch` contains lines of Onyx's code. The additions in this repository are offered under the same MIT licence. No Onyx Enterprise Licence content is included.
