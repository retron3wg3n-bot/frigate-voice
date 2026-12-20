# FILE: __main__.py - the entry point. Python runs this file for "python -m frigate_voice" (what run.sh does).
# Bring in main(), which reads the command-line options and starts the app.
from .app import main

# Start Frigate Voice.
main()
