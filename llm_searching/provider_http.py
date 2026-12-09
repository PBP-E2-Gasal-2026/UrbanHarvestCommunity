"""Cancellable OpenRouter calls through the official ``openrouter`` SDK.

The SDK's HTTP timeout only bounds inactivity, so a response that trickles in
could hold a worker forever. Each call therefore runs in a short-lived spawned
process and the coordinator enforces a total deadline, then reaps the process.
The child never receives database connections or Django model objects; it gets
only the API key and a plain request dict, and returns only the message text.
"""

import multiprocessing
import time

from .exceptions import ProviderUnavailable

MAX_CONTENT_CHARS = 65536
REQUEST_TIMEOUT_MS = 30000
DEADLINE_SECONDS = 35


def _chat_worker(sender, api_key, request, server_url):
    try:
        from openrouter import OpenRouter

        # retry_config=None disables the SDK's default hour-long backoff retries.
        with OpenRouter(
            api_key=api_key,
            server_url=server_url,
            timeout_ms=REQUEST_TIMEOUT_MS,
            retry_config=None,
        ) as client:
            result = client.chat.send(**request)
        content = result.choices[0].message.content
        if not isinstance(content, str) or len(content) > MAX_CONTENT_CHARS:
            raise ValueError("Provider content is not bounded text")
        sender.send(("ok", content))
    except Exception:  # noqa: BLE001 - sanitize the isolated network boundary
        sender.send(("error", ""))
    finally:
        sender.close()


def bounded_chat(
    request, *, api_key, deadline_seconds=DEADLINE_SECONDS, server_url=None
):
    """Send one chat completion and return the assistant's text content."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_chat_worker,
        args=(sender, api_key, request, server_url),
        name="llm-provider-request",
        daemon=True,
    )
    started = time.monotonic()
    try:
        process.start()
        sender.close()
        remaining = max(0, deadline_seconds - (time.monotonic() - started))
        if not receiver.poll(remaining):
            raise ProviderUnavailable("Provider total deadline exceeded")
        outcome, content = receiver.recv()
        if outcome != "ok":
            raise ProviderUnavailable("Provider request failed")
        return content
    except (OSError, EOFError, RuntimeError) as exc:
        raise ProviderUnavailable("Provider process unavailable") from exc
    finally:
        sender.close()
        receiver.close()
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            process.close()
