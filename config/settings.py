"""Centralized configuration management for agents and tasks."""
import os
import yaml
from pathlib import Path
from typing import Dict, Any


def get_project_root() -> Path:
    """
    Get the project root directory.

    Returns:
        Path object pointing to project root
    """
    return Path(__file__).parent.parent


def config() -> Dict[str, Any]:
    """
    Load agent configurations from YAML file.

    Returns:
        Dictionary containing agent configurations
    """
    config_path = get_project_root() / 'config' / 'agents.yaml'

    if not config_path.exists():
        raise FileNotFoundError(f"Agent config file not found: {config_path}")

    with open(config_path, 'r', encoding='utf-8') as file:
        agents_config = yaml.safe_load(file)

    return agents_config


def task_config() -> Dict[str, Any]:
    """
    Load task configurations from YAML file.

    Returns:
        Dictionary containing task configurations
    """
    config_path = get_project_root() / 'config' / 'tasks.yaml'

    if not config_path.exists():
        raise FileNotFoundError(f"Task config file not found: {config_path}")

    with open(config_path, 'r', encoding='utf-8') as file:
        tasks_config = yaml.safe_load(file)

    return tasks_config


# Environment-based settings
class Settings:
    """Application settings from environment variables."""

    # API Keys
    OPENAI_API_KEY: str = os.getenv('OPENAI_API_KEY', '')
    SERPER_API_KEY: str = os.getenv('SERPER_API_KEY', '')

    # Model Configuration
    OPENAI_MODEL: str = os.getenv('OPENAI_MODEL', 'gpt-4o-mini')

    # Flask Configuration
    SECRET_KEY: str = os.getenv('SECRET_KEY', 'change-this-in-production')
    FLASK_ENV: str = os.getenv('FLASK_ENV', 'development')
    FLASK_DEBUG: bool = os.getenv('FLASK_DEBUG', 'True').lower() == 'true'

    # Authentication
    ADMIN_PASSWORD: str = os.getenv('ADMIN_PASSWORD', 'admin123')

    # Paths
    PROJECT_ROOT: Path = get_project_root()
    DATA_DIR: Path = PROJECT_ROOT / 'data'
    OUTPUT_DIR: Path = PROJECT_ROOT / 'outputs'
    LOG_DIR: Path = OUTPUT_DIR / 'logs'
    EVENT_HISTORY_DIR: Path = DATA_DIR / 'event_history'
    INSTRUCTIONS_DIR: Path = DATA_DIR / 'instructions'

    # File paths
    VENUE_DETAILS_FILE: Path = DATA_DIR / 'venue_details.json'
    RESUME_FILE: Path = DATA_DIR / 'resume.md'

    @classmethod
    def ensure_directories(cls):
        """Create necessary directories if they don't exist."""
        dirs = [
            cls.DATA_DIR,
            cls.OUTPUT_DIR,
            cls.LOG_DIR,
            cls.EVENT_HISTORY_DIR,
            cls.INSTRUCTIONS_DIR,
            cls.OUTPUT_DIR / 'articles',
            cls.OUTPUT_DIR / 'events',
            cls.OUTPUT_DIR / 'jobs',
        ]
        for directory in dirs:
            directory.mkdir(parents=True, exist_ok=True)

    @classmethod
    def validate(cls):
        """Validate required settings."""
        if not cls.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY environment variable is required")


# Create settings instance
settings = Settings()
