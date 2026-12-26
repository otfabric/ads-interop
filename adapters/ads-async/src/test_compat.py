# SPDX-License-Identifier: MIT
"""Tests of compat.py. The build of the image runs them, and in the image
`python3 -m unittest` does."""

import asyncio
import unittest

import compat
from ads_async import exceptions
from ads_async.asyncio.client import _BlockingRequest

UPSTREAM = _BlockingRequest.wait


class Owner:
    """Sends nothing, and answers when it has an answer."""

    def __init__(self, answer=None):
        self.answer = answer

    async def send(self, request, *, response_handler):
        if self.answer is not None:
            await response_handler("header", self.answer)


async def request(owner, disconnected=False, timeout=2.0):
    error = asyncio.Event()
    if disconnected:
        error.set()
    async with _BlockingRequest(owner, "request", error) as r:
        try:
            return await r.wait(timeout=timeout)
        finally:
            await asyncio.sleep(0)
            left = asyncio.all_tasks() - {asyncio.current_task()}
            for task in left:
                task.cancel()
            if left and _BlockingRequest.wait is compat.wait:
                raise AssertionError("tasks are left: %s" % left)


class Compat(unittest.TestCase):
    def setUp(self):
        compat.apply()
        self.addCleanup(setattr, _BlockingRequest, "wait", UPSTREAM)

    def test_answer(self):
        self.assertEqual(asyncio.run(request(Owner("answer"))), "answer")

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            asyncio.run(request(Owner(), timeout=0.01))

    def test_disconnected(self):
        with self.assertRaises(exceptions.DisconnectedError):
            asyncio.run(request(Owner(), disconnected=True))

    def test_other_version(self):
        with self.assertRaisesRegex(RuntimeError, "review it"):
            compat.apply("0.3.2")

    def test_still_needed(self):
        """Fails when the package or Python no longer need compat.py: remove it then."""
        _BlockingRequest.wait = UPSTREAM
        with self.assertWarns(RuntimeWarning), self.assertRaisesRegex(TypeError, "coroutines is forbidden"):
            asyncio.run(request(Owner("answer")))


if __name__ == "__main__":
    unittest.main()
