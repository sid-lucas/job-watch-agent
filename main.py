"""job-watch: opens the terminal app (Textual), keyboard only.

    python main.py

The collection on the command line (RSS and career sites): python -u -m scripts.collect
"""
from job_watch.tui.app import main

if __name__ == "__main__":
    main()
