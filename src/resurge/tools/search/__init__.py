"""Search backends and the router that fans out across them."""

from .base import KINDS, SearchBackend, SearchError
from .ddgs_backend import DDGSBackend
from .github import GitHubBackend
from .google_news import GoogleNewsBackend
from .hackernews import HackerNewsBackend
from .parallel_mcp import ParallelMCPBackend
from .router import SearchRouter, default_backends, rrf_merge
from .wikipedia import WikipediaBackend

__all__ = [
    "KINDS",
    "DDGSBackend",
    "GitHubBackend",
    "GoogleNewsBackend",
    "HackerNewsBackend",
    "ParallelMCPBackend",
    "SearchBackend",
    "SearchError",
    "SearchRouter",
    "WikipediaBackend",
    "default_backends",
    "rrf_merge",
]
