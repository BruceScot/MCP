"""PyInstaller entry point (relative imports in kbe_bridge/__main__.py need a package context).

catia-mcp itself is not bundled: the platform pushes it as a compiled package (stacks/catia/mcp/scripts/build_package.py),
so the exe holds no catia-mcp code. What catia-mcp imports must still be in the exe; ``_bundled_for_catia_mcp`` is
never called, it only makes PyInstaller collect those modules (tests/test_packages.py keeps the list complete).
"""

from kbe_bridge.__main__ import main


def _bundled_for_catia_mcp():  # pragma: no cover - read by PyInstaller, never run
    import argparse  # noqa: F401
    import base64  # noqa: F401
    import bisect  # noqa: F401
    import collections  # noqa: F401
    import collections.abc  # noqa: F401
    import concurrent.futures  # noqa: F401
    import contextlib  # noqa: F401
    import ctypes  # noqa: F401
    import dataclasses  # noqa: F401
    import difflib  # noqa: F401
    import functools  # noqa: F401
    import importlib.util  # noqa: F401
    import inspect  # noqa: F401
    import json  # noqa: F401
    import logging  # noqa: F401
    import math  # noqa: F401
    import os  # noqa: F401
    import pathlib  # noqa: F401
    import queue  # noqa: F401
    import re  # noqa: F401
    import subprocess  # noqa: F401
    import sys  # noqa: F401
    import tempfile  # noqa: F401
    import threading  # noqa: F401
    import time  # noqa: F401
    import typing  # noqa: F401

    import anyio.to_thread  # noqa: F401
    import mcp.server.fastmcp  # noqa: F401
    import mcp.types  # noqa: F401
    import pydantic  # noqa: F401
    import pythoncom  # noqa: F401
    import pywintypes  # noqa: F401
    import win32api  # noqa: F401  (kbe-bridge doctor)
    import win32com.client.dynamic  # noqa: F401
    import win32con  # noqa: F401
    import win32security  # noqa: F401


if __name__ == "__main__":
    main()
