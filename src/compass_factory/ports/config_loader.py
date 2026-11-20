"""Port protocol for loading cascaded factory configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from compass_factory.core.models import FactoryConfig


class ConfigLoaderPort(Protocol):
    """Contract for resolving configuration across global, repo docs, and repo YAML."""

    def load(
        self,
        repo_path: Path,
        global_config_path: Path | None = None,
    ) -> FactoryConfig:
        """Resolve effective FactoryConfig for a repository."""
        ...
