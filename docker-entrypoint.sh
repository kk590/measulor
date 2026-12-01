#!/bin/sh
# Start as root. Dropping privileges with setpriv crashed Render (exit 128)
# because the slim image does not ship a working setpriv.
echo "measulor listening on ${PORT:-5000}"
exec "$@"
