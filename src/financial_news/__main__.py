"""CLI entry point: ``python -m financial_news --transport {stdio,http}``."""

from __future__ import annotations

import argparse
import sys

from financial_news.config import Settings, load_settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="financial-news-mcp")
    parser.add_argument("--transport", choices=["stdio", "http"], default=None)
    args = parser.parse_args()

    try:
        settings = load_settings()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(2)

    if args.transport is not None:
        settings = Settings.model_validate(
            {**settings.model_dump(), "mcp_transport": args.transport}
        )

    from financial_news.server import serve

    serve(settings)


if __name__ == "__main__":
    main()
