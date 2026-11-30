"""Update helper for Google Antigravity products installed from tarballs.

Modules are deliberately independent and dependency-injected:

    paths    -- where the installs are, and what version they contain (no network)
    sources  -- network sources + pure parsers for their payloads
    versions -- pure version comparison
    update   -- download / verify / extract / atomic swap
    notify   -- desktop popup delivery
    cli      -- wiring only
"""

__version__ = "0.1.0"
