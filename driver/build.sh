#!/bin/sh
# Builds driver_pucklink.dll with MinGW-w64. Usage: driver/build.sh <folder with Valve's openvr_driver.h>
#
# SteamVR is built with Microsoft's compiler. For simple classes like these, MinGW lays everything out the
# same way, except a method that returns a struct by value. GetPose is the only one, so the header is
# patched to spell out what Microsoft's compiler does: the caller passes a pointer to fill in.
set -e
headers=$(cd "$1" && pwd)
cd "$(dirname "$0")"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
sed 's/virtual DriverPose_t GetPose() = 0;/virtual DriverPose_t *GetPose( DriverPose_t *pOut ) = 0;/' "$headers/openvr_driver.h" > "$tmp/openvr_driver.h"
grep -q 'GetPose( DriverPose_t \*pOut )' "$tmp/openvr_driver.h"
x86_64-w64-mingw32-g++ -std=c++17 -O2 -Wall -Wextra -shared -static -s -isystem "$tmp" driver.cpp \
  -o pucklink/bin/win64/driver_pucklink.dll -lws2_32
