import argparse
import os

import uvicorn

from .api import create_app
from .compiler import FakeProvider, OpenAIProvider


def main():
    parser = argparse.ArgumentParser(description="IntentDiff local operator workspace")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--live", action="store_true", help="Send task and issue text to configured OpenAI model")
    parser.add_argument("--demo-faults", action="store_true", help="Enable controlled demo faults")
    args = parser.parse_args()
    provider = FakeProvider()
    if args.live:
        provider = OpenAIProvider(
            os.getenv("OPENAI_API_KEY"), os.getenv("INTENTDIFF_OPENAI_MODEL"),
            os.getenv("INTENTDIFF_OPENAI_BASE_URL"),
        )
    uvicorn.run(create_app(provider=provider, demo_faults=args.demo_faults),
                host="127.0.0.1", port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
