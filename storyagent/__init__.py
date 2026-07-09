"""storyagent - a safety-first bedtime story agent.

Public surface used by main.py, the eval harness, and tests.
"""
from .config import Config, Personalization, get_api_key
from .errors import AppError, SafetyBlocked
from .pipeline import StoryResult, generate_story, narrate_story
from .safety import SafetyPolicy
from .session import StorySession
from .trace import RunTrace

__all__ = [
    "Config",
    "Personalization",
    "get_api_key",
    "AppError",
    "SafetyBlocked",
    "StoryResult",
    "generate_story",
    "narrate_story",
    "SafetyPolicy",
    "StorySession",
    "RunTrace",
]
