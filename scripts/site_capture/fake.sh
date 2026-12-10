#!/bin/bash
# Prints a scripted agent transcript, then idles. Staged demo only.
cat "$1"
exec sleep 86400
