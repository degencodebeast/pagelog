"""Rules version label. Written into every receipt; `pagelog --version` prints it.
The label is frozen by the rules-freeze ticket; a change to any rule changes the label."""
VERSION = "pagelog-rules-0.1-dev"


def version() -> str:
    return VERSION
