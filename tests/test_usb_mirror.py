# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1 = (ROOT / "scripts" / "usb-mirror.ps1").read_text(encoding="utf-8")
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
    ):
        assert parameter in PS1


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
    assert "function Write-ScanProgress" in PS1
    assert '"{0}: {1}/{2} entries ({3}%), {4} files" -f $Phase, $Current, $Total, $percent, $Files' in PS1
    assert '$status += " - " + $display' in PS1
    assert "Get-EntryScans -Entries $localSourceEntries -Phase 'Local entries'" in PS1
    assert "Get-EntryScans -Entries $cloudSourceEntries -Phase 'Cloud entries'" in PS1
    assert "Get-EntryScans -Entries $targetEntries -Phase 'Target entries'" in PS1
    assert 'Write-Host ("Scanning {0} ({1} entries)..." -f $Phase, $total)' in PS1
    assert "-EntryIndex $index -EntryTotal $total -BaseFiles $fileCount -EntryName $entry.RelativePath" in PS1
    assert "($fileCount % 250) -eq 0" in PS1
    assert "foreach ($fileInfo in $currentInfo.EnumerateFiles())" in PS1
    assert "foreach ($dirInfo in $currentInfo.EnumerateDirectories())" in PS1
    assert "[System.IO.Directory]::GetFiles($current)" not in PS1
    assert "New-Object System.IO.FileInfo($filePath)" not in PS1
    assert "if ($Interactive)" in PS1
    assert "Analysis only; nothing was written. Use -Apply or -Interactive to write." in PS1
    assert "Read-Host 'Apply? (y/N)'" not in PS1
    assert "Delete extraneous files on the USB drive" not in PS1


def test_analysis_combines_roots_and_builds_copy_delete_work():
    assert "function Get-DirectoryMap" in PS1
    assert "function Get-EntryScans" in PS1
    assert "$sourceScans[$key] = $scanSet[$key]" in PS1
    assert "foreach ($key in @($targetScans.Keys | Sort-Object))" in PS1
    assert "Reason = 'extra files in target'" in PS1
    assert (
        "if ($excludedEntryKeys.ContainsKey($key)) { 'no_usb excluded' } "
        "else { 'not in selected sources' }"
    ) in PS1
    assert "Copy Local: {0} entries, {1} files, {2}" in PS1
    assert "Copy Cloud: {0} entries, {1} files, {2}" in PS1
    assert "Delete: {0} entries, {1} files, {2}" in PS1
    assert "USB free: {0}; projected after delete/copy: {1}" in PS1
    assert "not enough free space even after deletions; Apply is disabled" in PS1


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


def test_apply_deletes_first_then_copies_planned_files():
    delete_stale = PS1.index(
        "Remove-StaleTargetEntries -TargetRootValue $TargetRoot "
        "-StaleEntries $staleTargetEntries.ToArray()"
    )
    delete_entry = PS1.index(
        "Invoke-EntryDeletePlan -Files $entryDeleteFiles.ToArray() "
        "-Directories $entryDeleteDirs.ToArray()"
    )
    delete_loose = PS1.index("Invoke-LooseDeletePlan -Plan $loosePlan -TargetRootValue $TargetRoot")
    copy_files = PS1.index("$currentStep = 'copy files'")
    copy_call = PS1.index("Copy-FileDataOnly -Source $file.Source")
    assert delete_stale < delete_entry < delete_loose < copy_files < copy_call
    assert "Copying files ({0} files, {1})..." in PS1
    assert "Deleting stale target entries" in PS1
    assert "Deleting extra entry files/folders" in PS1
    assert "ERROR during mirror apply [" in PS1
    assert "Mirror finished successfully." in PS1

def test_data_only_copy_uses_streams_without_robocopy():
    assert "function Copy-FileDataOnly" in PS1
    assert "function Initialize-NativeHelpers" in PS1
    assert "public static bool CopyFileDataOnly" in PS1
    assert "string sourcePath = ToExtendedPath(source);" in PS1
    assert "string destinationPath = ToExtendedPath(destination);" in PS1
    assert "new FileStream(sourcePath" in PS1
    assert "new FileStream(destinationPath" in PS1
    assert "src.CopyTo(dst, 1048576)" in PS1
    assert "File.SetLastWriteTimeUtc(destinationPath" in PS1
    assert "robocopy" not in PS1.lower()
    assert "FileAttributes.ReadOnly | FileAttributes.Hidden | FileAttributes.System" in PS1
    assert "File.GetAttributes(extendedPath)" in PS1
    assert "File.SetAttributes(extendedPath, attrs & ~blocking)" in PS1
    assert "for ($attempt = 1; $attempt -le 3; $attempt++)" in PS1
    assert "Start-Sleep -Milliseconds 250" in PS1
    assert "after 3 attempts: " in PS1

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
    assert "if ($mirrorMode -and $targetExists)" in PS1
    assert "Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot" in PS1
    assert "if (-not $NoDelete)" not in PS1

def test_copy_progress_and_error_handling():
    assert "Copying files: {0}/{1} ({2}%), {3}" in PS1
    assert "Write-Progress -Activity 'USB mirror apply'" in PS1
    assert "copyFailed++" in PS1
    assert "Mirror finished with copy errors: {0} of {1} files failed." in PS1
    assert "ERROR during mirror apply [" in PS1
    assert "Mirror finished successfully." in PS1

def test_no_usb_marker_uses_simple_top_level_text_match():
    assert "function Test-MetaNoUsbTrue" in PS1
    assert "'^no_usb:\\s*true\\s*(#.*)?$'" in PS1
    assert "$extendedMetaPath = Get-ExtendedPath $MetaPath" in PS1
    assert "[System.IO.File]::ReadAllLines($extendedMetaPath)" in PS1
    assert "[System.IO.File]::ReadLines(" not in PS1
    assert "ConvertFrom-Yaml" not in PS1
    assert "Import-Module" not in PS1
    assert "NoUsb = Test-MetaNoUsbTrue -MetaPath $metaPath" in PS1
    assert INCLUDED_FILTER in PS1
    assert EXCLUDED_FILTER in PS1
    assert "Entries with no_usb: true in meta.yaml are skipped" in PS1
    assert "Skipped by no_usb: {0} entries (use -IncludeNoUsb to include)" in PS1
    assert "no_usb excluded" in PS1
    assert "No entries selected for USB mirror; nothing to do." in PS1
    assert "exit 0" in PS1


def test_usb_only_aborts_without_selection_and_skips_loose_plan():
    assert "if ($UsbOnly -and $includedEntries.Count -eq 0)" in PS1
    assert "if (-not $UsbOnly) {" in PS1
    assert "New-LooseMirrorPlan -Roots $looseRoots -TargetRootValue $TargetRoot" in PS1
    assert "$loosePlan = $null" in PS1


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
    assert "Join-Path $TargetRoot $entry.RelativePath" in PS1
    assert "Destination = $DriveRoot" not in PS1
    assert "Join-Path $DriveRoot $entry.RelativePath" not in PS1
    assert "Join-Path $DriveRootValue $MarkerName" in PS1
    start = PS1.index("$currentStep = 'copy files'")
    end = PS1.index("} catch {\n    $line", start)
    block = PS1[start:end]
    assert "Copying files" in block
    assert "Copy-FileDataOnly -Source $file.Source" in block
    assert "$dirExtended = Get-ExtendedPath $dir.Destination" in block
    assert "[System.IO.Directory]::CreateDirectory($dirExtended)" in block
    copy_helper = PS1[PS1.index("function Copy-FileDataOnly {") : PS1.index("function Remove-FileRobust {")]
    assert "Directory]::CreateDirectory((Get-ExtendedPath $parent))" in copy_helper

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
    assert "$localEntries = @(Get-ArchiveEntries -RootPath $Source -Location 'local')" in PS1
    assert "$cloudEntries = @(Get-ArchiveEntries -RootPath $CloudSource -Location 'cloud')" in PS1
    assert "$allEntries = @($localEntries + $cloudEntries)" in PS1
    assert "$targetEntries = @(Get-ArchiveEntries -RootPath $TargetRoot -Location 'target')" in PS1
    for name in (
        "Test-SourceLooksPopulated",
        "Test-DeleteSourceSafe",
        "Assert-SafeToWrite",
        "Copy-FileDataOnly",
    ):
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
    assert "Remove-StaleTargetEntries" in PS1
    assert "Analyzing overlay: $Overlay; mode: $modeLabel" in PS1
    assert "function Get-LooseTree" in PS1
    assert "function New-LooseMirrorPlan" in PS1
    assert "function Copy-FileDataOnly" in PS1
    assert "function Invoke-LooseDeletePlan" in PS1
    assert "Loose file exists in both Local and Cloud" in PS1
    assert "Stale loose" not in PS1 or "stale loose" in PS1


def test_loose_files_are_planned_copied_and_removed_before_copies():
    assert "function Get-LooseTree" in PS1
    assert "function New-LooseMirrorPlan" in PS1
    assert "Write-Host (\"Scanning loose files (\" + $root.Location + \")...\")" in PS1
    assert "Write-Host 'Scanning loose files (target)...'" in PS1
    assert "Loose files (target)" in PS1
    assert "foreach ($fileInfo in $currentInfo.EnumerateFiles())" in PS1
    assert "($fileCount % 100) -eq 0" in PS1
    assert "Length = $fileInfo.Length" in PS1
    assert "Location = $root.Location" in PS1
    assert "RelativePath = '(loose files)'" in PS1
    assert "Reason = 'stale loose files'" in PS1
    assert "Invoke-LooseDeletePlan -Plan $loosePlan -TargetRootValue $TargetRoot" in PS1
    assert r"RelativePath = '(loose files)\' + $file.RelativePath" in PS1
    assert "function Copy-FileDataOnly" in PS1
    assert "function Invoke-LooseDeletePlan" in PS1
    assert "Removed stale loose file" in PS1


def test_no_usb_is_excluded_and_include_flag_restores_it():
    assert INCLUDED_FILTER in PS1
    assert EXCLUDED_FILTER in PS1
    assert "Entries with no_usb: true in meta.yaml are skipped" in PS1
    assert "$excludedEntryKeys[$entry.RelativePath.ToLowerInvariant()] = $true" in PS1
    assert "no_usb excluded" in PS1
    assert "-IncludeNoUsb" in PS1
    assert "$_.NoUsb -ne $true" in PS1

def test_special_filenames_do_not_abort_directory_scan_and_delete_robustly():
    assert "function Format-PathForDisplay" in PS1
    assert '$script:ScanWarnings = 0' in PS1
    assert "Scan warnings: {0}" in PS1
    for name in ("Get-ArchiveEntries", "Get-DirectoryMap", "Get-LooseTree"):
        start = PS1.index(f"function {name} {{")
        block = PS1[start:]
        end = block.find("\n}\n", 1)
        if end != -1:
            block = block[: end + 2]
        assert "Get-RelativePath" not in block, name
        assert "RelativePath = $relative" in block or "RelativePath = ''" in block, name
    assert "$currentItem.RelativePath + '\\' + $fileInfo.Name" in PS1
    assert "$currentItem.RelativePath + '\\' + $dirInfo.Name" in PS1
    assert "Cannot inspect file " in PS1
    assert "function Remove-FileRobust" in PS1
    assert "function Remove-DirectoryRobust" in PS1
    assert "class RetroArchiveNative" in PS1
    assert "DeleteFileW" in PS1
    assert "RemoveDirectoryW" in PS1
    assert "[RetroArchiveNative]::DeleteFileForce($Path)" in PS1
    assert "[RetroArchiveNative]::DeleteDirectoryForce($Path)" in PS1
    assert "Remove-FileRobust -Path $file.FullName" in PS1
    assert "Remove-FileRobust -Path $filePath" in PS1
    assert "Remove-DirectoryRobust -Path $entry.FullName" in PS1


def test_long_paths_use_extended_paths_for_scan_copy_and_delete():
    assert "public static string ToExtendedPath(string path)" in PS1
    assert 'path.StartsWith("\\\\\\\\?\\\\")' in PS1
    assert '"\\\\\\\\?\\\\UNC\\\\" + path.Substring(2)' in PS1
    assert "WNetGetConnectionW" in PS1
    assert "function Get-ExtendedPath" in PS1
    assert "function Join-PathValue" in PS1
    assert "function Test-DirectoryPathExists" in PS1
    assert "function Get-FileInfoSafe" in PS1
    for name in ("Get-ArchiveEntries", "Get-DirectoryMap", "Get-LooseTree"):
        start = PS1.index(f"function {name} {{")
        block = PS1[start:]
        end = block.find("\n}\n", 1)
        if end != -1:
            block = block[: end + 2]
        assert "New-Object System.IO.DirectoryInfo((Get-ExtendedPath" in block, name
    assert "[RetroArchiveNative]::DeleteDirectoryForce($Path)" in PS1
    assert "Directory]::GetFileSystemEntries($dirExtended)" in PS1
    assert "Directory]::Delete($dirExtended, $false)" in PS1
    assert "Removed empty stale loose folder" in PS1
    assert "Mirror finished with folder errors: {0} folders could not be created." in PS1
    assert "if ($folderFailures -gt 0 -or $copyFailed -gt 0)" in PS1
    assert "Join-PathValue -BasePath $entryCopyDest -ChildPath $sourceFile.RelativePath" in PS1
    assert "Join-PathValue -BasePath $entryCopyDest -ChildPath $dirInfo.RelativePath" in PS1

def test_loose_copy_plan_keeps_file_metadata_and_copy_uses_it():
    start = PS1.index("function New-LooseMirrorPlan {")
    end = PS1.index("function Invoke-LooseDeletePlan {", start)
    block = PS1[start:end]
    assert "Length = $file.Length" in block
    assert "LastWriteTimeUtc = $file.LastWriteTimeUtc" in block
    assert "Location = $file.Location" in block
    assert (
        "Copy-FileDataOnly -Source $file.Source -Destination $file.Destination "
        "-LastWriteTimeUtc $file.LastWriteTimeUtc"
    ) in PS1

def test_root_metadata_dirs_logos_and_tools_are_mirrored_with_cloud_priority():
    assert "function Test-RootMetadataDir" in PS1
    assert "function Test-MetadataMirrorPath" in PS1
    assert "$Name -eq '_logos' -or $Name -eq '_tools'" in PS1
    assert "IncludeRootMetadata" in PS1
    assert "-IncludeRootMetadata $true" in PS1
    assert (
        "$allowMetadataDir = $IncludeRootMetadata -and $atRoot -and "
        "(Test-RootMetadataDir $dirInfo.Name)"
    ) in PS1
    assert "Test-MetadataMirrorPath $file.RelativePath" in PS1
    assert "if ($root.Location -ne 'cloud')" in PS1
    assert "throw (\"Loose file exists in both Local and Cloud: \" + $file.RelativePath)" in PS1
    start = PS1.index("function Test-RootMetadataDir {")
    end = PS1.index("\n}\n", start)
    block = PS1[start : end + 2]
    assert "_inbound" not in block
    assert "_workbench" not in block
    assert "-not $allowMetadataDir -and (Test-IgnoredName $dirInfo.Name)" in PS1
    assert "Get-LooseTree -RootPath $root.Path -Location $root.Location" in PS1
    assert "Get-LooseTree -RootPath $TargetRootValue -Location 'target'" in PS1


def test_exfat_timestamps_are_clamped_and_warnings_aggregated():
    assert "function Get-MirrorTimestamp" in PS1
    assert "$script:ExFatMinTimestamp = [datetime]::new(1980, 1, 2" in PS1
    assert "$script:ExFatMaxTimestamp = [datetime]::new(2107, 12, 30" in PS1
    assert "DateTime min = new DateTime(1980, 1, 2" in PS1
    assert "DateTime max = new DateTime(2107, 12, 30" in PS1
    assert "if (target < min)" in PS1 and "target = min;" in PS1
    assert "target = max;" in PS1
    assert "Get-MirrorTimestamp ([datetime]$sourceFile.LastWriteTimeUtc)" in PS1
    assert "Get-MirrorTimestamp ([datetime]$file.LastWriteTimeUtc)" in PS1
    assert "LastWriteTimeUtc = $sourceTimestamp" in PS1
    assert "$script:TimestampWarnings = 0" in PS1
    assert "$script:TimestampWarnings++" in PS1
    assert "Timestamp warnings: {0} files copied without exact timestamp." in PS1
    assert "Copied file but could not set last-write time" not in PS1
