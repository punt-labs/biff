#!/bin/sh
exec python3 -I -S "${0%/*}/biff_session.py" tool-output
