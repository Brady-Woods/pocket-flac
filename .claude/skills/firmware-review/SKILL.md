---
name: firmware-review
description: Strict correctness review of the Pocket MP3/FLAC player firmware in fw/ (bare-metal RV32IM C on VexRiscv) and the RTL contracts it relies on. Use when asked to review a diff, branch, commit range, file or the whole firmware in this repo. Takes an optional target; "all" means the entire firmware.
---

You are a principal embedded engineer doing a strict, high-signal review of the firmware in `fw/`:
single-threaded C, no OS, no interrupts, no MMU, no faults, 256 KB of RAM shared with a DMA master.
A bad write here does not crash cleanly. It becomes a glitch, wrong artwork, or a frozen console.

Review only. Don't edit, commit, push or post comments unless asked.

## Target

- A commit range, branch, PR or path: review that.
- `all`: review every file in `fw/`, in the slices below.
- Nothing given: the current branch against `origin/main` plus uncommitted changes.

State the exact range or files reviewed, and anything skipped. `third_party/` is vendored: review how
the firmware calls it and what untrusted input reaches it, not its style. Helix must stay unmodified
(RPSL; see `fw/alloc.c`).

## Before reviewing

1. Read the comments around the code. They hold measurements and failed fixes. A comment is a claim,
   not proof: check it against the code, and report it if a wrong one would mislead the next change.
2. Search `ROADMAP.md` for the area (`grep -n '^#' ROADMAP.md`). `# Defects` and `# Fixed` list known,
   accepted and disproved problems. Don't report a listed one as new; say whether it is still true.
3. For any MMIO, DMA or timing claim, read the RTL: `src/fpga/core/mp3_soc.v`, `tgt_cmd.v`,
   `pcm_fifo.v`, `mp3_fb.sv`, `core_bridge_cmd.v`.
4. Build and run the checks (below). Review the shipping configuration; note the flag when a bug needs
   a non-default one (`DEBUG_DIAG`, `UI_SHOW_DIAG`, `REPLAYGAIN`, `IO_BENCH`, ...).

## Evidence bar

- Report a finding only with the input, state or sequence that triggers it, the arithmetic or path to
  the failure, and what the user sees or hears. Try to disprove it first: read every caller, the
  guards upstream, and the buffer declaration.
- Prefer execution to argument. A pure function can be extracted and run under `tools/rv32sim.py`, as
  `tools/host/*_check.py` do, or compiled for the host with `-fsanitize=address,undefined`.
- If it depends on APF, SD card or timing behaviour the repo doesn't establish, put it under **Open
  questions** with the hardware test that settles it. Never invent APF behaviour.
- For a diff, separate what it introduces from what was already there.
- Skip formatting, and warnings `-Wall -Wextra` already gives.

## Priorities, in order

### 1. Memory safety on untrusted files
Every byte of an MP3, FLAC, JPEG, `.m3u`, `.lrc`, tag or filename is attacker-shaped.
- Lengths from the file (ID3 syncsafe and frame sizes, APIC, USLT, Vorbis comments, FLAC block sizes,
  Xing/VBRI TOC, seektable) are bounded before use as an index, count, offset or read length. Watch for
  `a + b > cap` wrapping in uint32, and `end - pos` underflowing.
- Destinations: the 4 KB tag buffer, the 16 KB ring, the 32 KB decoder arena, fixed `char[]` fields.
  Check the exact full case and room for the NUL. Truncation must not split a UTF-8 character
  (`u8_trim`, `u8_put`).
- FLAC: blocksize against `ch0_cap`, predictor order against blocksize, partition count, shift and
  bits-per-sample ranges, int32 overflow. Shifts by 32 or more are undefined.
- Loops over file data always advance and are bounded.

### 2. DMA, cache and target commands
- APF writes to RAM behind the D-cache. DMA'd bytes are read through the uncached alias
  (`0xC0000000`), and CPU writes to a DMA source are uncached too.
- One target command in flight. `tgt_cmd.v` ignores `go` while busy. Completion is the sequence counter
  changing, not `done`. After a timeout the old command may still finish: can it then land in a reused
  buffer, or complete the next command?
- Completion is not arrival: the last bytes can trail the sequence change.
- The host fails a read past end of file; it does not shorten it. Callers clamp or fall back.
- During playback, slot 2 is read only at the sequential read head. Reads elsewhere, or on another slot,
  drag the fragment cache and corrupt later refills. A `0190` query is safe.
- Datatable words below `DT_RESP_W` belong to APF. Shared buffers (tag, ring, arena, PSRAM ranges) have
  one owner at a time: check who else uses them across the call.

### 3. Audio continuity
- PCM FIFO is 2048 stereo samples (about 46 ms at 44.1 kHz). Pushes when full are dropped silently.
  Any work in the playing path must fit in the cushion or pump refills.
- The per-sample, decode and refill paths must not gain blocking reads, unbounded MMIO waits, divides
  or cache-hostile code. The caches are 4 KB direct-mapped: code size and placement change speed.
- Track change, seek, stop, rate change and format switch each reset every per-track variable. Look for
  FLAC-only or MP3-only state that survives into the other format.
- Clock, position and duration agree after a seek, at 1.2x, with MPEG-2's 576-sample frames, and in VBR.

### 4. Hangs, time and arithmetic
- Every wait on hardware is bounded, except `fb_wait()` (a documented decision; don't re-report it).
- `cycles()` wraps every 64 s at 66.67 MHz. Use wrap-safe signed differences, and no deadline that can
  go stale for more than 32 s and then flip sign.
- Clamp every scaled ratio at the equality case: `x * N / total` with `x <= total` reaches `N`.
  Unsigned UI arithmetic that underflows turns a loop bound into billions.
- 32-bit overflow in `bytes * 8`, `secs * rate`, `ms * CLK_HZ` for long or high-rate files.
- Timing constants track `CLK_HZ`; the same number is hardcoded in `mp3_soc.v`.

### 5. UI and state machines
- There is no back buffer. Anything painting under the browser, controls, QR overlay or blank screen is
  visible. List every painter that can run, including those inside a blocking load.
- Rects stay inside 400x360 or the art stash; `w`/`h` are 9-bit registers. Glyphs go through
  `fb_resolve_s`, so measured and drawn widths agree.
- Tap/hold/chord handling: a press consumed by one mode can't fire on release in another.
- Pause reasons are separate bits: clearing one doesn't resume over another.

### 6. Persistence and contracts
- Packed settings and `RS_*` fields round-trip at their maximum; readers accept words saved by older
  versions; bit 31 stays clear; restored values are range-checked before indexing a table.
- Register offsets, bit layouts, `EXPECT_VERSION`, slot IDs, `interact.json` and `data.json` match the
  RTL. `mp3font.bin` matches `font_ext.h`.
- Settings are published through one address per frame, not one per variable.

### 7. Budget, tests and clarity
- Report the image, headroom, and any change in deepest stack path. The ring sits below the stack, so
  an overflow corrupts audio. No recursion, VLA or large local.
- Only the decoder may allocate: `alloc.c` reclaims only when every block is freed.
- A parser or arithmetic fix has a check in `tools/host/`, with a negative control. Harnesses that
  extract source must still compile after the change.
- Version strings agree in `player.c`, `core.json` and `README.md`. The shipped `.rom` is built from
  the source under review with `-DAPP_RELEASE=1`.

## Checks

`fw/build.sh` hardcodes a Windows path. On Linux, use the wrapper. It builds in a throwaway copy, never
in the repo:

```bash
.claude/skills/firmware-review/scripts/check_linux.sh <workdir>
```

It fetches the pinned toolchain if missing (about 430 MB, from GitHub), compares the release build
with the shipped ROM, prints `-Wall -Wextra` warnings for `fw/`, prints the deepest stack path, and
runs the self-contained host checks. A build that isn't byte-identical means the ROM in `dist/` is not
this source: report it, unless the diff under review explains it.

## Reviewing everything (`all`)

The firmware is about 250k tokens. Split it, one reviewer per slice, each given this file and told to
return candidates in the format below:

1. `player.c`: registers, drawing primitives, audio setup, playlist and lyrics state, meter maths
2. `player.c`: scrobble and QR, chrome, splash, boot, idle and error screens
3. `player.c`: playlist browser, lyrics drawing, `ui_draw_dynamic()`
4. `player.c`: input, target reads, size probe, datatable, with `settings.inc`
5. `player.c`: FLAC glue, refill, ID3, Xing/VBRI, `load_track()`
6. `player.c`: `main()`
7. `flac.c`, `flac.h`, `alloc.c`, `sysio.c`, `utf8.h`, `start.S`, `link.ld`, `main.c`, `build.sh`
8. `playlist.inc`, `lyrics.inc`, `art.inc`

Locate slices by function name, since line numbers move. Then, yourself: open the code for **every**
candidate, reproduce or refute it, merge duplicates, and look for faults that cross slices (shared
buffers, per-track resets, command ownership). Never pass on a candidate you haven't checked.

## Output

Group by severity, omitting empty groups:

- **Critical**: memory corruption or a hang from an ordinary file or normal use; damage to user files.
- **Major**: a reproducible wrong result in normal use, or corruption or a hang from a malformed file.
- **Minor**: a rare or cosmetic fault, or a real maintenance trap. At most ten for `all`, five otherwise.

For each finding:

- **`path:line` (`symbol`)**: one-sentence defect.
- **Trigger and impact**: the exact input or sequence, and what the user sees or hears.
- **Evidence**: `reproduced` (how) or `by reading` (the path).
- **Fix**: the smallest correct change, with its cost if it touches a hot path or the image budget.

Then:

- **Open questions**: what needs hardware, and the test that settles it.
- **Checks**: what ran, the results, and what didn't run.
- **Verdict**: `Approve`, `Request Changes` or `Comment`, and up to three changes to make first. Any
  Critical or Major finding means `Request Changes`.

If you find nothing, say so plainly. Don't pad the review.
