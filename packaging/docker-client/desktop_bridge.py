"""Download validated UTF-8 for the host clipboard launcher."""

import argparse
import sys

from terminal_copy.cli import NAME_HINT, service_url, transfer
from terminal_copy.identity import NAME


def main() -> int:
    parser = argparse.ArgumentParser(prog="pulltext")
    parser.add_argument("address", metavar="USER/ID")
    address: str = parser.parse_args().address
    parts = address.split("/")
    if len(parts) != 2 or not all(NAME.fullmatch(part) for part in parts):
        parser.error("Use a USER/ID address. " + NAME_HINT)
    try:
        text: str = transfer(service_url(), address)
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
    except (OSError, ValueError) as error:
        print(f"pulltext: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
