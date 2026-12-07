#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

echo '=== 1. Install build dependencies ==='
apt-get update
apt-get install -y ca-certificates curl git build-essential pkg-config xz-utils binutils file python3

test "$(uname -m)" = aarch64
test "$(getconf GNU_LIBC_VERSION)" = 'glibc 2.31'

echo '=== 2. Fetch pinned upstream source ==='
git clone --depth 1 --branch v1.4.0 https://github.com/vercel-labs/agent-desktop.git /tmp/agent-desktop
cd /tmp/agent-desktop
test "$(git rev-parse HEAD)" = 43d839c169979447d3f2773193fc99e41ee7fcde
git rev-parse HEAD > /out/upstream-commit.txt

echo '=== 3. Apply and audit AT-SPI patch ==='
python3 /build/patch_atspi.py
git diff --check
git diff -- crates/linux/src > /out/atspi-compat.patch
test -s /out/atspi-compat.patch
cat /out/atspi-compat.patch

echo '=== 4. Install Rust toolchain ==='
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain 1.89.0
source "$HOME/.cargo/env"
rustc --version

echo '=== 5. Run focused tests ==='
cargo test --locked -p agent-desktop-linux --lib interface_reads::tests

echo '=== 6. Build release binaries ==='
cargo build --locked --release -p agent-desktop
cargo build --locked --release -p agent-desktop-linux --bins

echo '=== 7. Verify ABI and create package ==='
for BIN in agent-desktop agent-desktop-linux-clipboard-owner; do
  file "target/release/$BIN"
  bash scripts/check-elf-glibc-floor.sh "target/release/$BIN" 2.31
  ldd "target/release/$BIN"
done
./target/release/agent-desktop version
PACKAGE=agent-desktop-v1.4.0-aarch64-glibc2.31-atspi-compat.tar.gz
tar -czf "/out/$PACKAGE" -C target/release agent-desktop agent-desktop-linux-clipboard-owner
cd /out
sha256sum "$PACKAGE" > checksums.txt
sha256sum -c checksums.txt
echo '=== Build complete ==='
