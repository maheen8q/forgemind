"""python -m forgemind.api [--port 8000]  then open http://127.0.0.1:8000"""

import argparse
import logging

import uvicorn
from dotenv import load_dotenv

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description="ForgeMind on this computer only.")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    print(f"Open http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port)  # never 0.0.0.0: no login


if __name__ == "__main__":
    main()
