# PyInstaller entry point: __main__.py uses package-relative imports, so start through the package.
from backbencher.__main__ import main

raise SystemExit(main())
