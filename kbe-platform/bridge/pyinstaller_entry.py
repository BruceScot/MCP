"""PyInstaller entry point (relative imports in kbe_bridge/__main__.py need a package context)."""

from kbe_bridge.__main__ import main

if __name__ == "__main__":
    main()
