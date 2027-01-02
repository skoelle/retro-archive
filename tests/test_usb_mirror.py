# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1 = (ROOT / "scripts" / "usb-mirror.ps1").read_text(encoding="utf-8")
CORE = (ROOT / "scripts" / "UsbMirrorCore.cs").read_text(encoding="utf-8")
TOOL_LAUNCHERS = {
    name: (ROOT / "scripts" / name).read_text(encoding="utf-8")
    for name in (
        "usb-mirror-tool.cmd",
        "usb-mirror-tool-all.cmd",
        "usb-mirror-tool-local.cmd",
        "usb-mirror-tool-cloud.cmd",
        "usb-mirror-tool-usbonly.cmd",
    )
}
OLD_LAUNCHERS = (
    "usb-mirror.cmd",
    "usb-mirror-all.cmd",
    "usb-mirror-local.cmd",
    "usb-mirror-cloud.cmd",
    "usb-mirror-usbonly.cmd",
    "usb-mirror-analyze.cmd",
)
README = (ROOT / "README.md").read_text(encoding="utf-8")
SPEC = (ROOT / "SPEC.md").read_text(encoding="utf-8")
PLAN = (ROOT / "PLAN.md").read_text(encoding="utf-8")
INCLUDED_FILTER = (
    "$includedEntries = @($allEntries | Where-Object { "
    "$IncludeNoUsb -or $_.NoUsb -ne $true })"
)
EXCLUDED_FILTER = (
    "$excludedEntries = @($allEntries | Where-Object { "
    "-not $IncludeNoUsb -and $_.NoUsb -eq $true })"
)


def test_powershell_script_header_and_parameters():
    assert "# Copyright (c) 2026 Stefan Koelle" in PS1
    assert "# Licensed under the MIT License" in PS1
    assert "// Copyright (c) 2026 Stefan Koelle" in CORE
    assert "// Licensed under the MIT License" in CORE
    for parameter in (
        "[string]$Source = ''",
        "[string]$CloudSource = ''",
        "[ValidateSet('all', 'local', 'cloud')]",
        "[string]$Overlay = 'all'",
        "[string]$Drive = ''",
        "[string]$Marker = '.retro-archive-usb'",
        "[string]$TargetFolder = 'RetroArchive'",
        "[switch]$Apply",
        "[switch]$Delete",
        "[switch]$NoDelete",
        "[switch]$UsbOnly",
        "[switch]$IncludeNoUsb",
        "[switch]$Interactive",
        "[int]$ScanWorkers = 0",
    ):
        assert parameter in PS1


def test_native_core_is_loaded_from_synced_file():
    assert "UsbMirrorCore.cs" in PS1
    assert "Add-Type -Path $corePath" in PS1
    assert "class RetroArchiveNative" in CORE
    assert "class UsbMirrorCore" in CORE
    assert "class UsbMirrorPlan" in CORE
    assert "class UsbMirrorOptions" in CORE
    assert "Add-Type" not in CORE


def test_default_source_and_drive_prompt():
    assert "$PSScriptRoot" in PS1
    assert "Split-Path -Parent $scriptFolder" in PS1
    assert "Read-Host $promptText" in PS1
    assert "function Normalize-DriveRoot" in PS1
    assert "Drive must be a single drive letter" in PS1
    assert "if ([string]::IsNullOrWhiteSpace($Drive))" in PS1


def test_safety_checks_before_writes():
    assert "function Assert-SafeToWrite" in PS1
    assert "Test-SourceLooksPopulated" in PS1
    assert "_inbound or at least one entry with meta.yaml is required" in PS1
    assert "USB marker file not found" in PS1
    assert "USB drive does not exist" in PS1
    assert "Test-Path -LiteralPath $markerPath -PathType Leaf" in PS1
    assert "Mirror refused: source looks empty" in PS1
    assert "Test-DeleteSourceSafe" in PS1
    assert "Assert-SafeToWrite -SourcePath" in PS1


def test_single_analysis_with_progress_and_default_delete():
    assert "if ($Delete -and $NoDelete)" in PS1
    assert "$mirrorMode = (-not $NoDelete)" in PS1
    assert "$plan = [UsbMirrorCore]::Analyze($options)" in PS1
    assert "if ($Interactive)" in PS1
    assert "Analysis only; nothing was written. Use -Apply or -Interactive to write." in PS1
    assert "Read-Host 'Apply? (y/N)'" not in PS1
    assert "Delete extraneous files on the USB drive" not in PS1
    assert 'Console.WriteLine("Scanning {0} ({1} entries)...")' not in CORE
    assert '"Scanning {0} ({1} entries)..."' in CORE
    assert '"{0}: {1}/{2} ({3}%), {4} files{5}"' in CORE
    assert '"{0}: {1} files, {2} folders{3}"' in CORE
    assert '"Scanned {0}: {1} entries, {2} files ({3:F1}s)"' in CORE
    assert "ConcurrentQueue<DirWorkItem>" in CORE
    assert "ConcurrentDictionary<string, FileRecord>" in CORE
    assert "ProcessDirectory(" in CORE
    assert "EnumerateFiles()" in CORE
    assert "EnumerateDirectories()" in CORE
    assert "Thread.Sleep(1)" in CORE
    assert "function Get-DirectoryMap" not in PS1
    assert "function Get-EntryScans" not in PS1


def test_analysis_combines_roots_and_builds_copy_delete_work():
    assert "function Assert-NoEntryConflicts" in PS1
    assert "Entry path exists in both Local and Cloud" in PS1
    assert "Reason = \"extra files in target\"" in CORE
    assert 'excludedKeys.Contains(key) ? "no_usb excluded" : "not in selected sources"' in CORE
    assert "Copy Local: {0} entries, {1} files, {2}" in PS1
    assert "Copy Cloud: {0} entries, {1} files, {2}" in PS1
    assert "Delete: {0} entries, {1} files, {2}" in PS1
    assert "USB free: {0}; projected after delete/copy: {1}" in PS1
    assert "not enough free space even after deletions; Apply is disabled" in PS1
    assert "CompareEntry(" in CORE
    assert "BuildLoosePlan(" in CORE
    assert "totalCopyBytes" in PS1


def test_entry_lists_and_single_apply_confirmation():
    assert "function Show-EntryList" in PS1
    assert "Press Enter for next page, Q to go back" in PS1
    assert "Actions: [L] Copy Local, [C] Copy Cloud, [D] Delete, [A] Apply, [Q] Cancel" in PS1
    assert "Show-EntryList -Title 'Copy Local' -Rows $copyLocalRows" in PS1
    assert "Show-EntryList -Title 'Copy Cloud' -Rows $copyCloudRows" in PS1
    assert "Show-EntryList -Title 'Delete' -Rows $deleteRowsSorted" in PS1
    assert "Apply {0} copy entries ({1}) and {2} delete entries ({3})? (y/N)" in PS1
    assert "Aborted; nothing was written." in PS1
    assert "Apply cancelled." in PS1
    assert "public UsbMirrorApplyResult Apply()" in CORE


def test_apply_deletes_first_then_copies_planned_files():
    delete_stale = CORE.index("Deleting stale target entries")
    delete_entry = CORE.index("Deleting extra entry files/folders")
    delete_loose = CORE.index("Deleting stale loose files/folders")
    copy_files = CORE.index("foreach (CopyFileOp file in CopyFiles)")
    copy_call = CORE.index("RetroArchiveNative.CopyFileDataOnly(")
    assert delete_stale < delete_entry < delete_loose < copy_files < copy_call
    assert "Copying files ({0} files, {1})..." in CORE
    assert '$applyResult = $plan.Apply()' in PS1
    assert "Mirror finished successfully." in PS1
    assert "Mirror finished with delete errors." in PS1


def test_data_only_copy_uses_streams_without_robocopy():
    assert "function Initialize-NativeHelpers" in PS1
    assert "public static bool CopyFileDataOnly" in CORE
    assert "string sourcePath = ToExtendedPath(source);" in CORE
    assert "string destinationPath = ToExtendedPath(destination);" in CORE
    assert "new FileStream(sourcePath" in CORE
    assert "new FileStream(destinationPath" in CORE
    assert "buffer = new byte[1048576];" in CORE
    assert "int read;" in CORE
    assert "while ((read = src.Read(buffer, 0, buffer.Length)) > 0)" in CORE
    assert "dst.Write(buffer, 0, read);" in CORE
    assert "onProgress(copied);" in CORE
    assert "Action<long> onProgress" in CORE
    assert "File.SetLastWriteTimeUtc(destinationPath" in CORE
    assert "robocopy" not in (PS1 + CORE).lower()
    assert "FileAttributes.ReadOnly | FileAttributes.Hidden | FileAttributes.System" in CORE
    assert "File.GetAttributes(extendedPath)" in CORE
    assert "File.SetAttributes(extendedPath, attrs & ~blocking)" in CORE


def test_low_overhead_copy_reuses_buffer_and_sets_timestamp_on_handle():
    assert "private static extern IntPtr CreateFileW(" in CORE
    assert "private static extern bool ReadFile(" in CORE
    assert "private static extern bool WriteFile(" in CORE
    assert "private static extern bool SetFileTime(" in CORE
    assert "private static extern bool CloseHandle(IntPtr hObject);" in CORE
    assert "sourceHandle = CreateFileW(sourcePath, GENERIC_READ, FILE_SHARE_READ," in CORE
    assert "destinationHandle = CreateFileW(destinationPath, GENERIC_WRITE, 0," in CORE
    assert "ClearBlockingAttributes(destinationPath);" in CORE
    assert "SetFileTime(destinationHandle, IntPtr.Zero, IntPtr.Zero, ref ft)" in CORE
    assert "destination is a folder" in CORE
    assert "byte[] copyBuffer = new byte[1048576];" in CORE
    assert "file.LastWriteTicksUtc, true, copyProgress, copyBuffer);" in CORE
    assert "file.LastWriteTicksUtc, true, null, copyBuffer);" in CORE
    assert "if (file.Length >= 1048576L)" in CORE
    assert "if (RetroArchiveNative.DirectoryExists(destination))" not in CORE
    assert "if (!string.Equals(parent, lastEnsuredParent, StringComparison.OrdinalIgnoreCase))" in CORE
    assert "(copyIndex & 15) == 0" in CORE
    assert "files/s" in CORE
    assert "if (SetFileTime(destinationHandle, IntPtr.Zero, IntPtr.Zero, ref ft))" not in CORE
    assert "File.SetLastWriteTimeUtc(destinationPath, target);" in CORE
    assert "for (int attempt = 1; attempt <= 3; attempt++)" in CORE
    assert "Thread.Sleep(250)" in CORE
    assert "after 3 attempts: " in CORE


def test_target_on_source_drive_or_overlapping_paths_is_refused():
    assert "function Assert-TargetDisjoint" in PS1
    assert "function Get-NormalizedDirectoryPath" in PS1
    assert "[System.IO.Path]::GetPathRoot($sourceFull)" in PS1
    assert "[System.IO.Path]::GetPathRoot($targetFull)" in PS1
    assert "$sourceRoot.TrimEnd('\\') -ieq $targetRoot.TrimEnd('\\')" in PS1
    assert "target drive is the same drive as the source" in PS1
    assert "target and source paths overlap" in PS1
    assert "StartsWith($targetPrefix" in PS1
    assert "StartsWith($sourcePrefix" in PS1
    assert "Assert-TargetDisjoint -SourcePath $Source -TargetPath $TargetRoot" in PS1
    call_at = PS1.index("Assert-TargetDisjoint -SourcePath $Source -TargetPath $TargetRoot")
    assert call_at < PS1.index("Analyzing overlay: $Overlay; mode: $modeLabel")


def test_mirror_mode_is_wired_to_default_delete_and_nodelete_opt_out():
    assert "$mirrorMode = (-not $NoDelete)" in PS1
    assert "if ($mirrorMode -and -not $deleteSourceSafe)" in PS1
    assert "if (MirrorMode)" in CORE
    assert "if (options.MirrorMode && targetExists)" in CORE
    assert "Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot" in PS1
    assert "if (-not $NoDelete)" not in PS1


def test_copy_progress_and_error_handling():
    assert '"Copying files: {0}/{1} ({2}%), {3}"' in CORE
    assert "result.CopyFailures++" in CORE
    assert "Cannot copy " in CORE
    assert "after 3 attempts: " in CORE
    assert "Mirror finished with copy errors: {0} of {1} files failed." in PS1
    assert "Mirror finished with folder errors: {0} folders could not be created." in PS1
    assert "ERROR during mirror apply: " in PS1
    assert "Mirror finished successfully." in PS1


def test_no_usb_marker_uses_simple_top_level_text_match():
    assert 'new Regex(@"^no_usb:\\s*true\\s*(#.*)?$"' in CORE
    assert "File.ReadAllLines(extended)" in CORE
    assert "File.ReadLines(" not in PS1 and "File.ReadLines(" not in CORE
    assert "ConvertFrom-Yaml" not in PS1 and "ConvertFrom-Yaml" not in CORE
    assert "Import-Module" not in PS1 and "Import-Module" not in CORE
    assert "NoUsb = MetaNoUsbTrue(metaPath)" in CORE
    assert INCLUDED_FILTER in PS1
    assert EXCLUDED_FILTER in PS1
    assert "Entries with no_usb: true in meta.yaml are skipped" in PS1
    assert "Skipped by no_usb: {0} entries (use -IncludeNoUsb to include)" in PS1
    assert "no_usb excluded" in CORE
    assert "No entries selected for USB mirror; nothing to do." in PS1
    assert "exit 0" in PS1


def test_usb_only_aborts_without_selection_and_skips_loose_plan():
    assert "if ($UsbOnly -and $includedEntries.Count -eq 0)" in PS1
    assert "if (!options.UsbOnly)" in CORE
    assert (
        "BuildLoosePlan(options, workers, reporter, plan, copyRows, deleteRows, looseEntrySkipDirs)"
    ) in CORE
    assert "$options.UsbOnly = [bool]$UsbOnly" in PS1


def test_target_folder_validates_simple_and_reserved_names():
    assert "function Assert-TargetFolderName" in PS1
    assert "$TargetFolder = Assert-TargetFolderName -Name $TargetFolder" in PS1
    assert "Target folder must not be empty." in PS1
    assert "$value.Contains('..')" in PS1
    assert "path separators, wildcards or invalid characters" in PS1
    assert "'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$'" in PS1
    assert "reserved Windows device name" in PS1


def test_target_paths_stay_below_target_folder_and_copy_on_apply():
    assert "$TargetRoot = Join-Path $DriveRoot $TargetFolder" in PS1
    assert "Assert-TargetDisjoint -SourcePath $Source -TargetPath $TargetRoot" in PS1
    assert "Destination = $DriveRoot" not in PS1 and "Destination = $DriveRoot" not in CORE
    assert "Join-Path $DriveRoot $entry.RelativePath" not in PS1
    assert "Join-Path $DriveRootValue $MarkerName" in PS1
    assert "string entryDestRoot = JoinPath(targetRoot, sourceEntry.RelativePath);" in CORE
    assert "DestinationRoot = entryDestRoot" in CORE
    assert "DestinationRoot = options.TargetRoot" in CORE
    assert "Directory.CreateDirectory(" not in CORE or "ToExtendedPath" in CORE
    assert "[System.IO.Directory]::CreateDirectory(" not in PS1


def test_drive_listing_filters_network_system_and_source_drives():
    assert "function Get-EligibleDriveIds" in PS1
    assert "SELECT DeviceID FROM Win32_LogicalDisk WHERE (DriveType = 2 OR DriveType = 3)" in PS1
    assert "FROM Win32_LogicalDisk WHERE (" in PS1
    assert "AND (DriveType = 2 OR DriveType = 3)" in PS1
    assert "$systemDrive = $env:SystemDrive" in PS1
    assert "$_.DeviceID -ine $systemDrive" in PS1
    assert "[System.IO.Path]::GetPathRoot($SourcePath)" in PS1
    assert "$_.DeviceID -ine $sourceRoot" in PS1
    assert "HasMarker = (Test-Path -LiteralPath $markerPath -PathType Leaf)" in PS1
    for label in ("Letter", "VolumeName", "FileSystem", "Size", "Free", "Marker"):
        assert label in PS1
    assert "No eligible local drives found" in PS1
    assert "network, system and source drives are hidden" in PS1
    assert "exit 1" in PS1
    assert not re.search(r"['\"][A-Za-z]:", PS1)
    assert not re.search(r"\b[A-Za-z]:\\", PS1)


def test_marker_first_fast_path_queries_only_the_marker_drive():
    assert "function Get-MarkerDriveIds" in PS1
    assert "function Get-DriveDiskDetails" in PS1
    assert "$eligibleDriveIds = @(Get-EligibleDriveIds -SourcePath $Source)" in PS1
    assert "$markerDriveIds = @(Get-MarkerDriveIds -DeviceIds $eligibleDriveIds -MarkerName $Marker)" in PS1
    assert "if ($markerDriveIds.Count -eq 1)" in PS1
    assert "$candidatesToQuery = $markerDriveIds" in PS1
    assert "$header = 'Available local drive (marker drive only; other drives were not queried):'" in PS1
    assert "-DeviceIds $candidatesToQuery" in PS1
    assert "foreach ($deviceId in $DeviceIds)" in PS1
    assert "foreach ($disk in $disks)" in PS1


def test_marker_creation_prompt_is_explicit_and_never_overwrites():
    assert "function Confirm-MarkerFile" in PS1
    assert "function Assert-SafeSourceAndDrive" in PS1
    assert "function Assert-MarkerFile" in PS1
    assert "Marker file not found: $markerPath. Create it? (y/N)" in PS1
    assert "if ($answer -ne 'y')" in PS1
    assert "[System.IO.FileMode]::CreateNew" in PS1
    assert "USB marker path exists but is not a file" in PS1
    assert "Confirm-MarkerFile -DriveRootValue $DriveRoot -MarkerName $Marker" in PS1
    source_check = PS1.index("Assert-SafeSourceAndDrive -SourcePath $Source -DriveRootValue $DriveRoot")
    confirm_marker = PS1.index("Confirm-MarkerFile -DriveRootValue $DriveRoot -MarkerName $Marker")
    analysis = PS1.index("Analyzing overlay: $Overlay; mode: $modeLabel")
    assert source_check < confirm_marker < analysis
    assert "Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot" in PS1


def test_drive_prompt_preselects_single_marker_drive():
    assert "function Get-DriveCandidates" in PS1
    assert "$markerCandidates = @($driveCandidates | Where-Object { $_.HasMarker -eq $true })" in PS1
    assert "if ($markerCandidates.Count -eq 1)" in PS1
    assert "$suggestedDrive = $markerCandidates[0].Letter" in PS1
    assert "$promptText = \"USB drive letter [$suggestedDrive]\"" in PS1
    assert "Read-Host $promptText" in PS1
    assert "if ([string]::IsNullOrWhiteSpace($Drive) -and $suggestedDrive -ne '')" in PS1
    assert "$Drive = $suggestedDrive" in PS1


def test_archive_scan_is_computed_once_and_reused():
    assert PS1.count("Get-ArchiveEntries -RootPath $Source") == 1
    assert PS1.count("Get-ArchiveEntries -RootPath $CloudSource") == 1
    assert "$localEntries = @(Get-ArchiveEntries -RootPath $Source -Location 'local')" in PS1
    assert "$cloudEntries = @(Get-ArchiveEntries -RootPath $CloudSource -Location 'cloud')" in PS1
    assert "$allEntries = @($localEntries + $cloudEntries)" in PS1
    assert "$options.LocalEntries = [UsbMirrorEntryInfo[]]$localEntries" in PS1
    assert "$options.CloudEntries = [UsbMirrorEntryInfo[]]$cloudEntries" in PS1
    assert "options.LocalEntries != null" in CORE
    assert "options.CloudEntries != null" in CORE
    for name in ("Test-SourceLooksPopulated", "Test-DeleteSourceSafe", "Assert-SafeToWrite"):
        start = PS1.index(f"function {name} {{")
        block = PS1[start:]
        end = block.find("\n}\n", 1)
        if end != -1:
            block = block[: end + 2]
        assert "Get-ArchiveEntries" not in block, name
    assert "param([string]$SourcePath, [bool]$HasEntries)" in PS1
    assert "[bool]$SourcePopulated" in PS1
    assert "$sourcePopulated = Test-SourceLooksPopulated -SourcePath $Source -HasEntries $hasEntries" in PS1
    assert "$deleteSourceSafe = Test-DeleteSourceSafe -SourcePath $Source -HasEntries $hasEntries" in PS1
    assert "Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot" in PS1


def test_mode_launcher_cmd_files_start_interactive_tool_and_pause():
    expected = {
        "usb-mirror-tool.cmd": "-IncludeNoUsb -Interactive",
        "usb-mirror-tool-all.cmd": "-IncludeNoUsb -Overlay all -Interactive",
        "usb-mirror-tool-local.cmd": "-IncludeNoUsb -Overlay local -Interactive",
        "usb-mirror-tool-cloud.cmd": "-IncludeNoUsb -Overlay cloud -Interactive",
        "usb-mirror-tool-usbonly.cmd": "-Overlay all -UsbOnly -Interactive",
    }
    assert set(TOOL_LAUNCHERS) == set(expected)
    for name, flags in expected.items():
        content = TOOL_LAUNCHERS[name]
        assert "@echo off" in content
        assert "# Copyright" not in content
        assert "rem Copyright (c) 2026 Stefan Koelle" in content
        assert "rem Licensed under the MIT License" in content
        invocation = (
            "powershell -NoProfile -ExecutionPolicy Bypass -File "
            f'"%~dp0usb-mirror.ps1" {flags} %*'
        )
        assert invocation in content
        assert 'set "EXIT_CODE=%ERRORLEVEL%"' in content
        assert "\npause\n" in content
        assert "exit /b %EXIT_CODE%" in content
        assert content.index("pause") < content.index("exit /b %EXIT_CODE%")
    for old in OLD_LAUNCHERS:
        assert not (ROOT / "scripts" / old).exists()


def test_readme_documents_tool_launchers_progress_and_checklist():
    assert "## 🔌 USB mirror (Windows)" in README
    for token in (
        "usb-mirror.ps1",
        "UsbMirrorCore.cs",
        "usb-mirror-tool.cmd",
        "usb-mirror-tool-all.cmd",
        "usb-mirror-tool-local.cmd",
        "usb-mirror-tool-cloud.cmd",
        "usb-mirror-tool-usbonly.cmd",
        "_tools",
        "-Interactive",
        "-Apply",
        "-NoDelete",
        "-Delete",
        "-UsbOnly",
        "-IncludeNoUsb",
        "-ScanWorkers",
        "-Drive",
        "-Marker",
        "-Source",
        "-CloudSource",
        "-Overlay",
        "-TargetFolder",
        "RetroArchive",
        "reserved Windows",
        "No eligible local drives",
        "Local entries:",
        "Scanning loose files (target)...",
        "Copy Local",
        "Copy Cloud",
        "Delete",
        "USB free",
        "projected free space",
        "25 entries per page",
        "Apply N copy entries and M delete entries? (y/N)",
        "no_usb: true",
        ".retro-archive-usb",
        "exFAT",
        "Manual Windows test checklist",
        "Create it? (y/N)",
        "-Overlay all",
        "Dropbox\\RetroArchive",
        "docs/screenshots/02-copy-progress.png",
        "docs/usb-mirror-screenshots.md",
    ):
        assert token in README


def test_spec_and_plan_document_tool_and_review_flow():
    for token in (
        "-TargetFolder",
        "RetroArchive",
        "Win32_LogicalDisk",
        "`DriveType` 2",
        "`DriveType` 4",
        "SystemDrive",
        "reserved Windows device names",
        "/E",
        "Create it? (y/N)",
        "-Overlay all|local|cloud",
        "-CloudSource",
        "ARCHIVE_CLOUD_ROOT",
        "-NoDelete",
        "-IncludeNoUsb",
        "-ScanWorkers",
        "UsbMirrorCore.cs",
        "no_usb",
        "v0.79",
        "v0.80",
        "usb-mirror-tool.cmd",
        "usb-mirror-tool-all.cmd",
        "Local entries: n/N (p%), F files",
        "Copy Local",
        "Copy Cloud",
        "Apply N copy entries and M delete entries? (y/N)",
        "obsolete managed launcher files",
    ):
        assert token in SPEC
    assert "-TargetFolder" in PLAN
    assert "Win32_LogicalDisk" in PLAN
    assert "USB mirror target folder and drive selection" in PLAN
    assert "v0.22" in PLAN
    assert "interactive review tool" in PLAN


def test_overlay_modes_merge_roots_and_abort_on_conflicts():
    assert "function Assert-CloudSource" in PS1
    assert "function Assert-NoEntryConflicts" in PS1
    assert "Entry path exists in both Local and Cloud" in PS1
    assert "$Overlay = $Overlay.Trim().ToLowerInvariant()" in PS1
    assert "$includeLocal = ($Overlay -eq 'all' -or $Overlay -eq 'local')" in PS1
    assert "$includeCloud = ($Overlay -eq 'all' -or $Overlay -eq 'cloud')" in PS1
    assert "Join-Path $sourceParent 'Dropbox\\RetroArchive'" in PS1
    assert "Assert-TargetDisjoint -SourcePath $CloudSource -TargetPath $TargetRoot" in PS1
    assert "AssertNoEntryConflicts(allEntries)" in CORE
    assert "Entry path exists in both Local and Cloud; resolve conflicts before mirroring: " in CORE
    assert "Analyzing overlay: $Overlay; mode: $modeLabel" in PS1
    assert "$options.IncludeLocal = [bool]$includeLocal" in PS1
    assert "$options.IncludeCloud = [bool]$includeCloud" in PS1
    assert "BuildLoosePlan(" in CORE
    assert "Loose file exists in both Local and Cloud: " in CORE


def test_loose_files_are_planned_copied_and_removed_before_copies():
    assert "private static void BuildLoosePlan(" in CORE
    assert "Scanning loose files (" in CORE
    assert "Scanning loose files (target)..." in CORE
    assert '"Loose files (target)"' in CORE
    assert "0} files, {1} folders" in CORE
    assert 'RelativePath = "(loose files)"' in CORE
    assert 'Reason = "stale loose files"' in CORE
    assert "Removed stale loose file: " in CORE
    assert "Removed empty stale loose folder: " in CORE
    assert "Stale loose folder not empty, keeping: " in CORE
    assert (
        "BuildLoosePlan(options, workers, reporter, plan, copyRows, deleteRows, looseEntrySkipDirs)"
    ) in CORE
    delete_loose = CORE.index("Deleting stale loose files/folders")
    copy_files = CORE.index("foreach (CopyFileOp file in CopyFiles)")
    assert delete_loose < copy_files
    assert "LooseDeleteFiles" in CORE
    assert "LooseDeleteDirs" in CORE
    assert "scanTree" not in CORE


def test_incomplete_target_entry_without_metadata_is_matched_instead_of_deleted_as_loose():
    assert "var sourceEntryKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);" in CORE
    assert "sourceEntryKeys.Add(entry.RelativePath.ToLowerInvariant());" in CORE
    assert (
        "DiscoverEntriesInternal(options.TargetRoot, \"target\", reporter, \"target\", sourceEntryKeys)"
    ) in CORE
    assert (
        "var looseEntrySkipDirs = new HashSet<string>(sourceEntryKeys, StringComparer.OrdinalIgnoreCase);"
    ) in CORE
    assert "if (knownEntryPaths != null && knownEntryPaths.Contains(relative))" in CORE
    assert (
        "if (loose && skipLooseEntries != null && skipLooseEntries.Contains(relative))"
    ) in CORE
    assert (
        "options.TargetRoot, true, workers, targetState, reporter, looseEntrySkipDirs);"
    ) in CORE
    process_at = CORE.index("private static void ProcessSourceEntries(")
    known_at = CORE.index("knownEntryPaths != null && knownEntryPaths.Contains(relative)")
    assert known_at < process_at
    skip_at = CORE.index("skipLooseEntries.Contains(relative)")
    meta_at = CORE.index('if (loose && FileExistsAndNotReparse(JoinPath(childFull, "meta.yaml")))')
    assert skip_at < meta_at
    known_meta_at = CORE.index('string metaPath = JoinPath(childFull, "meta.yaml");', known_at)
    assert known_at < known_meta_at


def test_discovery_reports_progress_and_does_not_descend_into_known_entries():
    assert "public void DiscoveryStart(string phase)" in CORE
    assert "public void ReportDiscovery(" in CORE
    assert (
        "public void DiscoveryComplete(string phase, long directories, int entries, TimeSpan elapsed)"
    ) in CORE
    assert 'WriteLineLocked("Discovering entries (" + phase + ")...");' in CORE
    assert '"Discovering entries ({0}): {1} dirs, {2} entries{3}"' in CORE
    assert '"Discovered entries ({0}): {1} entries, {2} directories ({3:F1}s)"' in CORE
    assert (
        "reporter.ReportDiscovery(phase, directories, results.Count, current.RelativePath, false);"
    ) in CORE
    assert "reporter.DiscoveryStart(phase);" in CORE
    assert "reporter.DiscoveryComplete(phase, directories, results.Count, stopwatch.Elapsed);" in CORE
    assert "private static List<UsbMirrorEntryInfo> DiscoverEntriesInternal(" in CORE
    assert "HashSet<string> knownEntryPaths)" in CORE
    known_at = CORE.index("knownEntryPaths != null && knownEntryPaths.Contains(relative)")
    push_line = "pending.Push(new DirNode { FullPath = childFull, RelativePath = relative });"
    push_at = CORE.index(push_line, known_at)
    assert known_at < push_at


def test_apply_creates_directories_lazily_and_copies_metadata_first():
    apply_start = CORE.index("public UsbMirrorApplyResult Apply()")
    copy_files = CORE.index("foreach (CopyFileOp file in CopyFiles)", apply_start)
    dir_loop = CORE.index("foreach (CopyDirOp dir in CopyDirs", apply_start)
    assert copy_files < dir_loop
    file_op = CORE[CORE.index("foreach (CopyFileOp file in CopyFiles)"):dir_loop]
    assert "EnsureDirectory(parent, ensuredDirs, failedDirs, result, progress)" in file_op
    assert "string parent = UsbMirrorCore.GetParentPath(destination);" in file_op
    compare_start = CORE.index("private static void CompareEntry(")
    compare_end = CORE.index("private static string targetEntryRoot(", compare_start)
    compare_block = CORE[compare_start:compare_end]
    assert 'bool aMeta = string.Equals(a, "meta.yaml", StringComparison.OrdinalIgnoreCase);' in compare_block
    assert "return aMeta ? -1 : 1;" in compare_block
    assert compare_block.index("bool aMeta") < compare_block.index("foreach (string key in sourceKeys)")


def test_no_usb_is_excluded_and_include_flag_restores_it():
    assert INCLUDED_FILTER in PS1
    assert EXCLUDED_FILTER in PS1
    assert "Entries with no_usb: true in meta.yaml are skipped" in PS1
    assert "excludedKeys.Contains(key) ? \"no_usb excluded\"" in CORE
    assert "options.IncludeNoUsb || !entry.NoUsb" in CORE
    assert "no_usb excluded" in CORE
    assert "-IncludeNoUsb" in PS1
    assert "$_.NoUsb -ne $true" in PS1


def test_special_filenames_do_not_abort_directory_scan_and_delete_robustly():
    assert "public static string EscapePath(string value)" in CORE
    assert "Cannot inspect file " in CORE
    assert "Cannot scan directory " in CORE
    assert "Scan warnings: {0}" in PS1
    assert "plan.ScanWarnings += sourceScan.Warnings" in CORE
    assert "plan.ScanWarnings += scan.Warnings" in CORE
    assert "class RetroArchiveNative" in CORE
    assert "DeleteFileW" in CORE
    assert "RemoveDirectoryW" in CORE
    assert "public static bool DeleteFileForce(string path)" in CORE
    assert "public static bool DeleteDirectoryForce(string path)" in CORE
    assert "RetroArchiveNative.DeleteFileForce(" in CORE
    assert "RetroArchiveNative.DeleteDirectoryForce(" in CORE
    for name, signature in (
        ("ProcessDirectory", "private static void ProcessDirectory("),
        ("DiscoverEntriesInternal", "private static List<UsbMirrorEntryInfo> DiscoverEntriesInternal("),
    ):
        start = CORE.index(signature)
        block = CORE[start:]
        end = block.find("\n    }\n", 1)
        if end != -1:
            block = block[: end + 6]
        assert "catch (Exception ex)" in block, name
    assert "Cannot remove stale target entry" in CORE
    assert "Cannot create folder " in CORE
    assert "Cannot remove file " in CORE


def test_long_paths_use_extended_paths_for_scan_copy_and_delete():
    assert "public static string ToExtendedPath(string path)" in CORE
    assert 'path.StartsWith("\\\\\\\\?\\\\")' in CORE
    assert '"\\\\\\\\?\\\\UNC\\\\" + path.Substring(2)' in CORE
    assert "WNetGetConnectionW" in CORE
    assert "GetMappedDriveUnc" in CORE
    assert "RetroArchiveNative.ToExtendedPath(" in CORE
    assert "new DirectoryInfo(RetroArchiveNative.ToExtendedPath" in CORE
    assert "public static string ToExtendedPath" in CORE
    assert "File.GetFileSystemEntries" not in CORE
    assert "RetroArchiveNative.GetFileSystemEntries(" in CORE
    assert "RetroArchiveNative.DirectoryExists(" in CORE
    assert "RetroArchiveNative.EnsureDirectory(" in CORE
    assert "private static bool EnsureDirectory(" in CORE
    assert "result.FolderFailures++" in CORE
    assert "Mirror finished with folder errors: {0} folders could not be created." in PS1
    assert (
        "if ($applyResult.DeleteFailures -gt 0 -or $applyResult.FolderFailures -gt 0 -or "
        "$applyResult.CopyFailures -gt 0)"
    ) in PS1
    assert "function Test-DirectoryPathExists" in PS1
    assert "function Get-ExtendedPath" in PS1


def test_loose_copy_plan_keeps_file_metadata_and_copy_uses_it():
    assert "LastWriteTicksUtc = sourceTimestamp.Ticks" in CORE
    assert "file.LastWriteTimeUtc.Ticks" in CORE
    assert "RetroArchiveNative.CopyFileDataOnly(" in CORE
    assert "source, destination, file.LastWriteTicksUtc, true" in CORE
    assert "Length = sourceFile.Length" in CORE
    assert "Location = location" in CORE
    assert "public string RelativePath" in CORE
    assert "public string Location" in CORE


def test_root_metadata_dirs_logos_and_tools_are_mirrored_with_cloud_priority():
    assert "private static bool IsRootMetadataDir(string name)" in CORE
    assert 'return name == "_logos" || name == "_tools";' in CORE
    assert "private static bool IsMetadataMirrorPath(string relativePath)" in CORE
    assert "IsMetadataMirrorPath(file.RelativePath)" in CORE
    assert 'if (location != "cloud")' in CORE
    assert '"Loose file exists in both Local and Cloud: " + file.RelativePath' in CORE
    assert "bool rootMetadata = loose && node.AtRoot && IsRootMetadataDir(dir.Name);" in CORE
    assert "if (loose && !rootMetadata && IsIgnoredName(dir.Name))" in CORE
    assert "if (loose && FileExistsAndNotReparse(JoinPath(childFull, \"meta.yaml\")))" in CORE


def test_progress_for_compare_copy_delete_and_folder_creation():
    assert "public bool ReportLine(string message, bool force)" in CORE
    assert 'Write-Host \'Checking archive sources...\'' in PS1
    assert '"Comparing {0}: {1}/{2} ({3}%) - entry: {4} ({5} files, {6} dirs)"' in CORE
    assert '"Comparing {0}: {1}/{2} ({3}%), {4}/{5} files - entry: {6}"' in CORE
    assert '"Finalizing plan..."' in CORE
    assert "Action<long> onProgress" in CORE
    assert '"Copying files: {0}/{1} ({2}%), {3}, file {4}%: {5}"' in CORE
    assert "CompletedBytes" not in CORE
    assert '"Deleting stale target entry: {0} ({1} items) - path: {2}"' in CORE
    assert "RetroArchiveNative.DeleteDirectoryForce(entryFullPath, deleteProgress)" in CORE
    assert '"Deleting extra entry files/folders: {0}/{1} files, {2}/{3} folders - path: {4}"' in CORE
    assert '"Creating folders: {0}/{1} - path: {2}"' in CORE
    assert "public static bool DeleteDirectoryForce(string path, Action<string> onItem)" in CORE
    assert "onItem != null" in CORE
    assert "onProgress(copied);" in CORE
    assert "public static string GetDisplayPath(string rootPath, string fullPath)" in CORE
    assert "File.SetAttributes(extendedPath, attrs & ~blocking)" in CORE
    assert "reporter.ReportLine(" in CORE
    assert "progress.ReportProgress(" in CORE


def test_console_progress_bar_with_redirect_fallback():
    assert "public bool ReportProgress(" in CORE
    assert "string lineMessage," in CORE
    assert "string barLabel," in CORE
    assert "double fraction," in CORE
    assert "string detail," in CORE
    assert "bool force)" in CORE
    assert "Console.IsOutputRedirected" in CORE
    assert "Console.IsErrorRedirected" in CORE
    assert "public void CompleteProgress()" in CORE
    assert "progress.CompleteProgress();" in CORE
    assert r'Console.Write("\r" + line);' in CORE
    assert "Console.Write(\"\\r\" + new string(' ', lastBarWidth) + \"\\r\");" in CORE
    assert "bar = new string('#', fill) + new string('-', barWidth - fill);" in CORE
    assert "chars[position] = '>';" in CORE
    assert "WriteBarLocked(barLabel, fraction, detail);" in CORE
    assert "WriteLineLocked(lineMessage);" in CORE
    assert '"Copying files", fraction' in CORE
    assert '"Deleting stale entry", -1' in CORE
    assert '"Deleting extra files", fraction' in CORE
    assert '"Creating folders", fraction' in CORE


def test_screenshots_page_and_images_exist():
    page = (ROOT / "docs" / "usb-mirror-screenshots.md").read_text(encoding="utf-8")
    assert "scripts/UsbMirrorCore.cs" in page
    assert "Linux test run" in page
    for name in (
        "01-analysis.png",
        "02-copy-progress.png",
        "03-delete-progress.png",
    ):
        image = ROOT / "docs" / "screenshots" / name
        assert image.is_file()
        data = image.read_bytes()
        assert len(data) > 10_000
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert f"screenshots/{name}" in page


def test_exfat_timestamps_are_clamped_and_warnings_aggregated():
    assert "DateTime min = new DateTime(1980, 1, 2" in CORE
    assert "DateTime max = new DateTime(2107, 12, 30" in CORE
    assert "if (target < min)" in CORE and "target = min;" in CORE
    assert "target = max;" in CORE
    assert "NormalizeTimestamp(" in CORE
    assert "if (utc < ExFatMinTimestamp)" in CORE
    assert "result.TimestampWarnings++" in CORE
    assert "$applyResult.TimestampWarnings -gt 0" in PS1
    assert "Timestamp warnings: {0} files copied without exact timestamp." in PS1
    assert "Copied file but could not set last-write time" not in (PS1 + CORE)
