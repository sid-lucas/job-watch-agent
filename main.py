"""job-watch from a checkout: the same as the job-watch command (the terminal app by default).

    python main.py                  # the terminal app
    python main.py collect --help   # a subcommand, as job-watch collect
"""
from job_watch.cli import main

if __name__ == "__main__":
    main()
