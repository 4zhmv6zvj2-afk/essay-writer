# Third-Party Components and Notices

This project (`essay-writer`) is licensed under the Apache License, Version 2.0
(see [`LICENSE`](LICENSE)).

When installed on supported platforms (`macos-arm64`, `linux-x64`, `windows-x64`),
Essay Writer downloads and caches a hash-verified native binary, `camp-cite-cli`,
from the `camp-cite-lean` project for deterministic `harvard_ctr`, `apa7`, and
(opt-in) `harvard_au` formatting. The pure-Python wheel itself does not bundle native binaries; users
who obtain `camp-cite-cli` receive the components listed below.

## 1. `camp-cite-cli` (`camp-cite-lean`)

- **Project:** `camp-cite-lean`
- **Pinned release:** `v0.4.0`
- **Source repository:** <https://github.com/4zhmv6zvj2-afk/camp-cite-lean>
- **Commit SHA:** `a7d72337ab6123f780e1ec80cdd3e4cf0b10ec74`
- **License:** Apache-2.0

## 2. Lean 4 Standard Library and Runtime

- **Toolchain:** `leanprover/lean4:v4.37.1`
- **Source repository:** <https://github.com/leanprover/lean4>
- **License:** Apache-2.0

## 3. `libuv` (linked by the Lean 4 runtime)

- **Project:** libuv
- **Source repository:** <https://github.com/libuv/libuv>
- **License:** MIT

## 4. `mimalloc` (linked by the Lean 4 runtime)

- **Project:** Microsoft mimalloc
- **Source repository:** <https://github.com/microsoft/mimalloc>
- **License:** MIT

## 5. GNU Multiple Precision Arithmetic Library (`libgmp`)

- **Project:** GNU MP (`libgmp`), statically linked into `camp-cite-cli` via the
  Lean 4 native runtime
- **Upstream website:** <https://gmplib.org/>
- **License:** Dual-licensed under GNU LGPL-3.0-or-later or GNU GPL-2.0-or-later
  (complete license texts provided in [`LICENSES/LGPL-3.0.txt`](LICENSES/LGPL-3.0.txt)
  and [`LICENSES/GPL-3.0.txt`](LICENSES/GPL-3.0.txt))

### LGPL-3.0 Section 4(d) Minimal Corresponding Source and Relinking Instructions

Under Section 4(d)(0) of the GNU Lesser General Public License v3.0, you have
the right to rebuild and relink `camp-cite-cli` against a modified version of
`libgmp` and run Essay Writer with your rebuilt binary:

1. Obtain the complete corresponding source for `camp-cite-cli` `v0.4.0` at
   commit `a7d72337ab6123f780e1ec80cdd3e4cf0b10ec74`:
   ```bash
   git clone https://github.com/4zhmv6zvj2-afk/camp-cite-lean.git
   cd camp-cite-lean
   git checkout a7d72337ab6123f780e1ec80cdd3e4cf0b10ec74
   ```
2. Install the pinned Lean 4 toolchain (`leanprover/lean4:v4.37.1`) via `elan`
   (or a toolchain linked against your modified `libgmp`) and rebuild:
   ```bash
   lake build camp-cite-cli
   ```
3. Point Essay Writer to your rebuilt binary with local unpinned opt-in:
   ```bash
   export CAMP_CITE_CLI_PATH="/path/to/camp-cite-lean/.lake/build/bin/camp-cite-cli"
   export CAMP_CITE_ALLOW_UNPINNED_CLI=1
   ```
