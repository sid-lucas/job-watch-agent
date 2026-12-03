"""Install the Chromium of Playwright for job-watch (career sites, ad pages, adding a company), then check
that it starts. With pipx, the playwright command is not on the PATH: this runs it in job-watch's own
environment.

    job-watch setup-browser
"""
import argparse
import subprocess
import sys


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch setup-browser", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(argv)
    print("Installing the Chromium of Playwright (once, about 150 MB)...", flush=True)
    done = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False)
    if done.returncode:
        raise SystemExit(f"The installation failed (exit status {done.returncode}): see the lines above.")
    try:                                        # a real start, headless, no page opened
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            playwright.chromium.launch(headless=True).close()
    except Exception as error:
        raise SystemExit(f"Chromium is installed but does not start ({type(error).__name__}): its system libraries "
                         f"may be missing. Install them with: sudo {sys.executable} -m playwright install-deps "
                         f"chromium") from None
    print("Chromium is ready.")
