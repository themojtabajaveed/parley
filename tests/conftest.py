"""Shared fixtures. Everything is offline; no API key is used (a placeholder satisfies config)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from docsdue_voice import db
from docsdue_voice.backends.sandbox import SandboxBackend
from docsdue_voice.config import Settings
from docsdue_voice.ledger.audit import AuditLog
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.service import Ledger

PLACEHOLDER_KEY = "offline-test-placeholder-not-a-key"


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


async def until(pred: Callable[[], bool], timeout: float = 2.0) -> None:
    """Poll a condition on the event loop (no wall-clock sleeps in assertions)."""
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        gemini_api_key=PLACEHOLDER_KEY, db_path=str(tmp_path / "voice.db"), _env_file=None
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def backend(conn) -> SandboxBackend:
    b = SandboxBackend(conn)
    b.reset()
    return b


@pytest.fixture
def audit(conn, clock) -> AuditLog:
    return AuditLog(conn, clock=clock)


@pytest.fixture
def ledger(conn, backend, audit, clock) -> Ledger:
    return Ledger(conn, backend, audit, ttl_s=120, undo_window_s=600, clock=clock)


@pytest.fixture
def guard(clock) -> ReadbackGuard:
    async def no_sleep(_s: float) -> None:
        return None

    return ReadbackGuard(ttl_s=120, grace_ms=400, clock=clock, sleep=no_sleep)


BANK = "rehan-traders:2026-11:bank_statement_business"
