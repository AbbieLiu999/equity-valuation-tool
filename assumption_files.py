"""Find assumptions files by name, regardless of case.

Tickers are written in upper case (MSFT) but the files may be named in lower case
(assumptions/msft.toml). macOS and Windows match file names regardless of case, Linux
doesn't, so the name is matched here instead of relying on the file system.
"""
from pathlib import Path

ASSUMPTIONS_DIR = Path("assumptions")


def find_file(name, directory=ASSUMPTIONS_DIR):
    """Return the path of `name` in `directory`, matching regardless of case, or None.

    Raises ValueError if more than one file matches (e.g. MSFT.toml and msft.toml on Linux),
    because it would be unclear which one is meant.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return None
    wanted = name.lower()
    matches = sorted(p for p in directory.iterdir() if p.is_file() and p.name.lower() == wanted)
    if len(matches) > 1:
        raise ValueError(f"more than one file matches {name} in {directory}: "
                         f"{', '.join(p.name for p in matches)}. Keep only one.")
    return matches[0] if matches else None


def find_assumptions(ticker, directory=ASSUMPTIONS_DIR):
    """Return the path of the company's assumptions file (<ticker>.toml, any case), or None."""
    return find_file(f"{ticker}.toml", directory)


def template_path(directory=ASSUMPTIONS_DIR):
    """The template's actual path, for error messages (falls back to the usual name)."""
    return find_file("template.toml", directory) or Path(directory) / "template.toml"
