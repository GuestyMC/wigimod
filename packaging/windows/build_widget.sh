#!/usr/bin/env bash
# Build the 5x4 WigiDash Manager widget DLL (net472) for WigiMod.
# Uses the real WigiDashWidgetFramework.dll when FRAMEWORK_DLL is provided or
# the Manager is installed in Wine/CI; otherwise compiles against the
# compile-only API stub in WigiDashWidgetFrameworkStub/.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT/packaging/windows"
DOTNET="${DOTNET:-dotnet}"
if ! command -v "$DOTNET" >/dev/null 2>&1; then
  if [ -x /tmp/opencode/dotnet/dotnet ]; then DOTNET=/tmp/opencode/dotnet/dotnet; fi
fi
STAGE="$ROOT/packaging/windows/stage/widget"
mkdir -p "$STAGE"
FRAMEWORK="${FRAMEWORK_DLL:-}"
if [ -z "$FRAMEWORK" ]; then
  echo "==> building WigiDashWidgetFramework compile stub"
  "$DOTNET" build WigiDashWidgetFrameworkStub/WigiDashWidgetFrameworkStub.csproj -c Release -v:minimal
  FRAMEWORK="$ROOT/packaging/windows/WigiDashWidgetFrameworkStub/bin/Release/net472/WigiDashWidgetFramework.dll"
fi
echo "==> building WigiMod widget DLL against $FRAMEWORK"
"$DOTNET" build WigiModWidget/WigiModWidget.csproj -c Release -v:minimal \
  -p:FrameworkDll="$FRAMEWORK"
DLL="$ROOT/packaging/windows/WigiModWidget/bin/Release/net472/7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11.dll"
cp -f "$DLL" "$STAGE/7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11.dll"
[ -f "$ROOT/packaging/windows/stage/preview_5x4.png" ] && cp -f "$ROOT/packaging/windows/stage/preview_5x4.png" "$STAGE/preview_5x4.png" || true
cp -f "$ROOT/packaging/windows/stage/thumb.png" "$STAGE/thumb.png" 2>/dev/null || true
cp -f "$ROOT/config/dashboard.default.json" "$STAGE/default-dashboard.json"
echo "==> widget staged at $STAGE"
