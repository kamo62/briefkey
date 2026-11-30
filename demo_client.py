"""Use a Briefkey grant without access to the admin or upstream credentials."""

import argparse
import getpass
from client_api import Broker, BrokerError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "catalog", "notifications", "reveal"])
    args = parser.parse_args()
    token = getpass.getpass("Briefkey grant: ").strip()
    try:
        result = Broker(token).call("POST", f"/sandbox/{args.action}")
    except BrokerError as error:
        raise SystemExit(str(error)) from None

    if args.action == "reveal":
        # A real consumer would pass the value to its SDK without printing it.
        if result["value"] != "fake-local-development-key":
            raise SystemExit("Unexpected dummy key")
        print("Dummy credential pulled and accepted by the demo client.")
    else:
        print(f"{args.action}: {result['status']}")


if __name__ == "__main__":
    main()
