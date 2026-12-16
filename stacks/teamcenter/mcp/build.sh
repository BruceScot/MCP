#!/bin/sh
# Build teamcenter-mcp.jar and the simulator fake-soa.jar (Java 11+ JDK). Development hosts only; Windows: build.cmd.
# Usage: ./build.sh [SOA_LIBS]   (without SOA_LIBS the server is compiled against fake-soa)
set -e
cd "$(dirname "$0")"
rm -rf build && mkdir -p build/fake build/main dist
javac --release 11 -encoding UTF-8 -nowarn -d build/fake $(find fake-soa/src -name '*.java')
jar cf dist/fake-soa.jar -C build/fake .
CP=${1:+"$1/*"}
CP=${CP:-dist/fake-soa.jar}
javac --release 11 -encoding UTF-8 -cp "$CP" -d build/main $(find src/main/java -name '*.java')
jar cfe dist/teamcenter-mcp.jar kbe.tcmcp.Main -C build/main .
echo "Built dist/teamcenter-mcp.jar and dist/fake-soa.jar"
