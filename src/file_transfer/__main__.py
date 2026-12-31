"""Start the window, or a transfer worker when called with --worker."""

import sys


def main() -> int:
    if "--worker" in sys.argv[1:]:
        from file_transfer import worker

        return worker.main()

    from file_transfer import window

    return window.main()


if __name__ == "__main__":
    sys.exit(main())
