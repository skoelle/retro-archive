# USB mirror screenshots

These terminal captures are generated from a Linux test run of the C# core (`scripts/UsbMirrorCore.cs`) against a small synthetic demo archive. They are not screenshots of the Windows PowerShell window, but show the actual console output, throttled progress lines and interactive progress bars rendered by the mirror core. Windows-only drive selection and marker prompts are not part of these captures.

## Analysis

Discovery, streaming entry scan, compare progress, loose-file scan and the analysis summary:

![USB mirror analysis capture](screenshots/01-analysis.png)

## Copy progress

During Apply the C# core renders a single-line progress bar with overall bytes, file counts, files/s, bytes/s and per-file progress for large files:

![USB mirror copy progress](screenshots/02-copy-progress.png)

## Stale entry cleanup

Recursive stale-entry deletion also renders an indeterminate progress bar with item counts and the current path:

![USB mirror stale entry cleanup](screenshots/03-delete-progress.png)

When output is redirected (for example in logs or terminal captures), the same progress is written as newline-terminated text lines instead of carriage-return bar updates.
