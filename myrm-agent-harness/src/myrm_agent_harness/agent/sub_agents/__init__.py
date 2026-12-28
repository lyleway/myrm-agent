"""Sub-agent subsystem — lifecycle management and configuration loading.

Configuration Architecture:
- Framework layer: Provides loading mechanism (config_loader.py)
- Business layer: Provides configuration content and policy

Configuration Loading:
- Business layer explicitly provides configuration directory path
- Framework layer loads and validates YAML files
- See `myrm-agent-server/app/config/subagents/_ARCH.md` (business layer) for format details

[INPUT]
- (none)

[OUTPUT]
- (none — consumers import the submodules by path)

[POS]
Sub-agent subsystem — lifecycle management and configuration loading.
"""
