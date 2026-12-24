#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec python3 -m hsb quickstart --engine rsinner "$@"
