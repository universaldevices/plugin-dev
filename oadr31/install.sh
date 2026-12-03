#!/usr/bin/env bash
cd "$(dirname "$0")"
if [ -x ".venv/bin/pip3" ]; then
    .venv/bin/pip3 install -r requirements.txt -c constraints.txt
else
    /usr/local/bin/pip3 install -r requirements.txt --user -c constraints.txt
fi