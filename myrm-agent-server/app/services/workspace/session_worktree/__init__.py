"""A git worktree per chat and repository: isolate, read, deliver, remove.

Import the submodules directly: ``chat/effective_workspace`` imports ``paths`` and ``isolate`` imports the chat service,
so a package that imported both here would close a cycle.
"""
