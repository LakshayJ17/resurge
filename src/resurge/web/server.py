"""Start the hosted website with the deployment's port and proxy settings."""

import logging
import os
from urllib.parse import urlparse

import uvicorn

from ..config import load_settings
from .hosted import HostedConfig, create_hosted_app


def main() -> None:
    settings = load_settings()
    config = HostedConfig()
    if config.public_url.startswith("http://") and urlparse(config.public_url).hostname not in {
        "localhost", "127.0.0.1", "::1"
    }:
        logging.warning("Use HTTPS for the public website to protect passwords and sessions.")
    uvicorn.run(create_hosted_app(config, settings), host=os.getenv("HOST", "127.0.0.1"),
                port=int(os.getenv("PORT", "8000")), proxy_headers=config.trust_proxy,
                forwarded_allow_ips="*" if config.trust_proxy else "127.0.0.1", server_header=False)


if __name__ == "__main__":
    main()
