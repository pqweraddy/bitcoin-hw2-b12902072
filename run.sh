#!/usr/bin/env bash
# Start the DAT.co Monitor web server
# Usage: ./run.sh
# Then open: http://localhost:5001

set -e
cd "$(dirname "$0")"

# Load .env if present
if [ -f .env ]; then
  export $(grep -v '^#' .env | xargs)
fi

python3 app.py
