# SPDX-License-Identifier: MIT
"""One method of ads-async 0.3.1 for Python 3.11 and later.

_BlockingRequest.wait, ads_async/asyncio/client.py:223-236 at commit 7aa39244,
passes a coroutine to asyncio.wait. Python 3.11 and later refuse that with a
TypeError, so that no function of the client that waits for an answer works.
The method here differs in what it gives to asyncio.wait, tasks, and in that it
cancels them afterwards. It changes nothing about ADS, and nothing else of the
package is replaced.
"""

import asyncio
import importlib.metadata

from ads_async import exceptions
from ads_async.asyncio.client import _BlockingRequest

AFFECTED = "0.3.1"


async def wait(self, timeout=2.0):
    answer = asyncio.create_task(self._event.wait())
    error = asyncio.create_task(self._error_event.wait())
    try:
        done, _ = await asyncio.wait({answer, error}, return_when=asyncio.FIRST_COMPLETED, timeout=timeout)
    finally:
        answer.cancel()
        error.cancel()
    if not done:
        raise TimeoutError(f"Response not received in {timeout} seconds")
    if error in done:
        raise exceptions.DisconnectedError("Disconnected")
    return self.response


def apply(version=None):
    """Replaces the method. Another version of the package needs a review, or no replacement."""
    version = version or importlib.metadata.version("ads-async")
    if version != AFFECTED:
        raise RuntimeError("compat.py is for ads-async %s, not %s: review it" % (AFFECTED, version))
    _BlockingRequest.wait = wait
