"""Shared test safety and Windows asyncio policy."""
import asyncio
import sys


def pytest_configure():
    if sys.platform == "win32" and hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
