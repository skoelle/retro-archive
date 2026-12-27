# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1 = (ROOT / "scripts" / "usb-mirror.ps1").read_text(encoding="utf-8")
CMD = (ROOT / "scripts" / "usb-mirror.cmd").read_text(encoding="utf-8")
LAUNCHER_FILES = {
    name: (ROOT / "scripts" / name).read_text(encoding="utf-8")
    for name in (
        "usb-mirror-all.cmd",
        "usb-mirror-local.cmd",
        "usb-mirror-cloud.cmd",
        "usb-mirror-usbonly.cmd",
        "usb-mirror-analyze.cmd",
    )
}
README = (ROOT / "README.md").read_text(encoding="utf-8")
SPEC = (ROOT / "SPEC.md").read_text(encoding="utf-8")
PLAN = (ROOT / "PLAN.md").read_text(encoding="utf-8")
ROOT_JOB_EXCLUDES = (
    "DirectoryExcludes = @($archiveRootExcludes + $driveRootExcludes + "
    "$alwaysExcludes + $noUsbExcludes)"
)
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


def test_single_analysis_and_unattended_apply():
    assert "if ($Delete -and $NoDelete)" in PS1
    assert "$mirrorMode = (-not $NoDelete)" in PS1
    assert "if (-not $Apply)" in PS1
    assert "Dry-run complete; nothing was written. Rerun with -Apply to apply." in PS1
    assert "Read-Host 'Apply? (y/N)'" not in PS1
    assert "Delete extraneous files on the USB drive" not in PS1
    assert "Delete preview (robocopy" not in PS1
    assert "Write-Host 'Dry-run preview (robocopy /MIR /L):'" in PS1
    assert "Write-Host 'Dry-run preview (robocopy /E /L):'" in PS1
    assert PS1.count("Invoke-MirrorPreview -Jobs") == 1
    assert "if ($mirrorMode) {" in PS1


def test_robocopy_options_and_exclusions():
    for option in (
        "/E",
        "/MIR",
        "/FFT",
        "/XJ",
        "/R:1",
        "/W:1",
        "/DCOPY:T",
        "/COPY:DT",
        "/NP",
        "/XD",
        "/XF",
        "/L",
    ):
        assert f"'{option}'" in PS1
    assert "/COPY:DAT" not in PS1
    assert "$options.Add('_*')" not in PS1
    assert "'_*'" not in PS1
    assert "function Get-ArchiveRootExcludes" in PS1
    assert "Join-Path $SourceRoot '@eaDir'" not in PS1
    assert "Join-Path $SourceRoot '#recycle'" in PS1
    assert "$childInfo.Name.StartsWith('_')" in PS1
    assert "$excludes.Add($childPath)" in PS1
    assert "if ($DirectoryExcludes.Count -gt 0)" in PS1
    assert "foreach ($excluded in $DirectoryExcludes)" in PS1
    assert "$options.Add($excluded)" in PS1
    assert "$archiveRootExcludes = @(Get-ArchiveRootExcludes -SourceRoot $Source)" in PS1
    assert "$driveRootExcludes = @(Get-DriveRootExcludes -DriveRootValue $DriveRoot)" in PS1
    assert "$alwaysExcludes = @('@eaDir')" in PS1
    assert "DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)" in PS1
    assert ROOT_JOB_EXCLUDES in PS1
    assert "$options.Add($MarkerName)" in PS1
    assert "if ($MirrorMode) {" in PS1


def test_drive_root_system_directories_are_excluded():
    assert "function Get-DriveRootExcludes" in PS1
    assert "Join-Path $DriveRootValue 'System Volume Information'" in PS1
    assert "Join-Path $DriveRootValue '$RECYCLE.BIN'" in PS1
    assert "$driveRootExcludes = @(Get-DriveRootExcludes -DriveRootValue $DriveRoot)" in PS1
    assert "DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)" in PS1
    assert ROOT_JOB_EXCLUDES in PS1


def test_ea_dir_excluded_everywhere_and_recycle_only_at_root():
    assert "Join-Path $SourceRoot '@eaDir'" not in PS1
    assert "$excludes.Add((Join-Path $SourceRoot '@eaDir'))" not in PS1
    assert "$alwaysExcludes = @('@eaDir')" in PS1
    assert "DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)" in PS1
    assert ROOT_JOB_EXCLUDES in PS1
    assert "$excludes.Add((Join-Path $SourceRoot '#recycle'))" in PS1
    assert "'_*'" not in PS1


def test_xd_receives_bare_ea_dir_and_root_only_underscore_paths():
    assert "$alwaysExcludes = @('@eaDir')" in PS1
    assert "$options.Add('/XD')" in PS1
    assert "foreach ($excluded in $DirectoryExcludes)" in PS1
    assert "$options.Add($excluded)" in PS1
    assert "DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)" in PS1
    assert ROOT_JOB_EXCLUDES in PS1
    root_start = PS1.index("function Get-ArchiveRootExcludes {")
    root_end = PS1.index("\n}\n", root_start) + 3
    root_block = PS1[root_start:root_end]
    assert "$childInfo.Name.StartsWith('_')" in root_block
    assert "$excludes.Add($childPath)" in root_block
    assert "Join-Path $SourceRoot '@eaDir'" not in root_block
    assert "Join-Path $SourceRoot '#recycle'" in root_block
    assert "'_*'" not in PS1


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
    assert call_at < PS1.index("Dry-run preview (robocopy /MIR /L)")
    assert call_at < PS1.index("$archiveRootExcludes = @(Get-ArchiveRootExcludes")


def test_archive_root_excludes_are_root_only_and_dynamic():
    assert "_*" not in PS1
    assert "Get-ArchiveRootExcludes -SourceRoot $Source" in PS1
    assert "$childInfo.Name.StartsWith('_')" in PS1
    assert "$excludes.Add((Join-Path $SourceRoot '@eaDir'))" not in PS1
    assert "$excludes.Add((Join-Path $SourceRoot '#recycle'))" in PS1
    assert "$childInfo.Name.StartsWith('_')" in PS1
    assert "$options.Add('/XD')" in PS1
    assert "$alwaysExcludes = @('@eaDir')" in PS1


def test_mirror_mode_is_wired_to_default_delete_and_nodelete_opt_out():
    preview = (
        "Invoke-MirrorPreview -Jobs $jobs -SourceRoot $Source "
        "-SourcePopulated $sourcePopulated"
    )
    assert f"{preview} " in PS1
    assert "DriveRootValue $DriveRoot -MarkerName $Marker -MirrorMode $mirrorMode" in PS1
    assert "-DeleteSourceSafe $deleteSourceSafe" in PS1
    assert "if ($mirrorMode) {" in PS1
    assert "if ($mirrorMode -and -not $deleteSourceSafe)" in PS1
    assert "Assert-SafeToWrite -SourcePath $SourceRoot" in PS1
    assert "if (-not $NoDelete)" not in PS1


def test_robocopy_exit_code_handling():
    assert "function Format-RobocopyResult" in PS1
    assert "$Code -ge 8" in PS1
    assert "Robocopy failed (exit code $Code" in PS1
    assert "$Code -band 1" in PS1
    assert "$Code -band 2" in PS1
    assert "$Code -band 4" in PS1
    assert "$LASTEXITCODE" in PS1
    assert "exit 1" in PS1


def test_no_usb_marker_uses_simple_top_level_text_match():
    assert "function Test-MetaNoUsbTrue" in PS1
    assert "'^no_usb:\\s*true\\s*(#.*)?$'" in PS1
    assert "ConvertFrom-Yaml" not in PS1
    assert "Import-Module" not in PS1
    assert "NoUsb = Test-MetaNoUsbTrue -MetaPath $metaPath" in PS1
    assert INCLUDED_FILTER in PS1
    assert EXCLUDED_FILTER in PS1
    assert "No entries selected for USB mirror; nothing to do." in PS1
    assert "exit 0" in PS1


def test_usb_only_builds_separate_jobs_and_keeps_delete_guard():
    assert "foreach ($entry in $selectedEntries)" in PS1
    assert "Join-Path $TargetRoot $entry.RelativePath" in PS1
    assert "Source = $entry.FullName" in PS1
    assert "if ($MirrorMode -and -not $DeleteSourceSafe)" in PS1
    assert "-DeleteSourceSafe $deleteSourceSafe" in PS1


def test_target_folder_validates_simple_and_reserved_names():
    assert "function Assert-TargetFolderName" in PS1
    assert "$TargetFolder = Assert-TargetFolderName -Name $TargetFolder" in PS1
    assert "Target folder must not be empty." in PS1
    assert "$value.Contains('..')" in PS1
    assert "path separators, wildcards or invalid characters" in PS1
    assert "'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$'" in PS1
    assert "reserved Windows device name" in PS1


def test_target_paths_stay_below_target_folder_and_create_only_on_apply():
    assert "$TargetRoot = Join-Path $DriveRoot $TargetFolder" in PS1
    assert "Assert-TargetDisjoint -SourcePath $Source -TargetPath $TargetRoot" in PS1
    assert "Destination = $TargetRoot" in PS1
    assert "Join-Path $TargetRoot $entry.RelativePath" in PS1
    assert "Destination = $DriveRoot" not in PS1
    assert "Join-Path $DriveRoot $entry.RelativePath" not in PS1
    assert "Join-Path $DriveRootValue $MarkerName" in PS1
    preview_start = PS1.index("function Invoke-MirrorPreview {")
    preview_end = PS1.index("\n}\n", preview_start) + 3
    assert "CreateDirectory" not in PS1[preview_start:preview_end]
    apply_start = PS1.index("function Invoke-MirrorApply {")
    apply_end = PS1.index("\n}\n", apply_start) + 3
    apply_block = PS1[apply_start:apply_end]
    assert "Test-Path -LiteralPath $TargetRoot -PathType Container" in apply_block
    assert "[System.IO.Directory]::CreateDirectory($TargetRoot)" in apply_block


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
    preview = PS1.index("Dry-run preview (robocopy /MIR /L)")
    assert source_check < confirm_marker < preview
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
    for name in (
        "Test-SourceLooksPopulated",
        "Test-DeleteSourceSafe",
        "Assert-SafeToWrite",
        "Invoke-MirrorPreview",
        "Invoke-MirrorApply",
    ):
        start = PS1.index(f"function {name} {{")
        block = PS1[start:]
        end = block.find("\n}\n", 1)
        if end != -1:
            block = block[: end + 2]
        assert "Get-ArchiveEntries" not in block, name
    assert "param([string]$SourcePath, [bool]$HasEntries)" in PS1
    assert "[bool]$SourcePopulated" in PS1
    assert "[bool]$DeleteSourceSafe" in PS1
    assert "$sourcePopulated = Test-SourceLooksPopulated -SourcePath $Source -HasEntries $hasEntries" in PS1
    assert "$deleteSourceSafe = Test-DeleteSourceSafe -SourcePath $Source -HasEntries $hasEntries" in PS1
    assert "-SourcePopulated $sourcePopulated" in PS1
    assert "-DeleteSourceSafe $deleteSourceSafe" in PS1
    assert "if ($MirrorMode -and -not $DeleteSourceSafe)" in PS1
    assert "Assert-SafeToWrite -SourcePath $SourceRoot -DriveRootValue $DriveRootValue" in PS1


def test_cmd_starter_invokes_powershell_and_pauses():
    assert "powershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0usb-mirror.ps1\" %*" in CMD
    assert 'set "EXIT_CODE=%ERRORLEVEL%"' in CMD
    assert "\npause\n" in CMD
    assert "exit /b %EXIT_CODE%" in CMD
    assert CMD.index("pause") < CMD.index("exit /b %EXIT_CODE%")
    assert "MIT License" in CMD


def test_readme_documents_usb_mirror_parameters_and_checklist():
    assert "## USB mirror (Windows)" in README
    for token in (
        "usb-mirror.ps1",
        "usb-mirror.cmd",
        "usb-mirror-all.cmd",
        "usb-mirror-local.cmd",
        "usb-mirror-cloud.cmd",
        "usb-mirror-usbonly.cmd",
        "usb-mirror-analyze.cmd",
        "_tools",
        "-Apply",
        "-NoDelete",
        "-Delete",
        "-UsbOnly",
        "-Drive",
        "-Marker",
        "-Source",
        "-CloudSource",
        "-Overlay",
        "-TargetFolder",
        "RetroArchive",
        "reserved Windows",
        "No eligible local drives",
        "Deletions are limited to",
        "robocopy `/L`",
        "without any",
        "further prompts",
        ".retro-archive-usb",
        "exFAT",
        "Manual Windows test checklist",
        "`no_usb: true`",
        "-IncludeNoUsb",
        "Create it? (y/N)",
        "-Overlay all",
        "Dropbox\\RetroArchive",
    ):
        assert token in README


def test_spec_and_plan_document_usb_target_folder_and_drive_list():
    for token in (
        "-TargetFolder",
        "RetroArchive",
        "Win32_LogicalDisk",
        "`DriveType` 2",
        "`DriveType` 4",
        "SystemDrive",
        "reserved Windows device names",
        "/MIR",
        "v0.15",
        "v0.22",
        "Create it? (y/N)",
        "-Overlay all|local|cloud",
        "-CloudSource",
        "ARCHIVE_CLOUD_ROOT",
        "-NoDelete",
        "-IncludeNoUsb",
        "no_usb",
        "v0.79",
    ):
        assert token in SPEC
    assert "-TargetFolder" in PLAN
    assert "Win32_LogicalDisk" in PLAN
    assert "USB mirror target folder and drive selection" in PLAN
    assert "v0.22" in PLAN


def test_overlay_modes_merge_roots_and_abort_on_conflicts():
    assert "function Assert-CloudSource" in PS1
    assert "function Assert-NoEntryConflicts" in PS1
    assert "Entry path exists in both Local and Cloud" in PS1
    assert "$Overlay = $Overlay.Trim().ToLowerInvariant()" in PS1
    assert "$includeLocal = ($Overlay -eq 'all' -or $Overlay -eq 'local')" in PS1
    assert "$includeCloud = ($Overlay -eq 'all' -or $Overlay -eq 'cloud')" in PS1
    assert "Join-Path $sourceParent 'Dropbox\\RetroArchive'" in PS1
    assert "Assert-TargetDisjoint -SourcePath $CloudSource -TargetPath $TargetRoot" in PS1
    assert "Get-StaleTargetEntries" in PS1
    assert "Remove-StaleTargetEntries" in PS1
    assert "Overlay mode: $Overlay; mode: $modeLabel" in PS1
    assert "function Get-LooseTree" in PS1
    assert "function New-LooseMirrorPlan" in PS1
    assert "function Show-LoosePlan" in PS1
    assert "function Invoke-LoosePlanApply" in PS1
    assert "Loose file exists in both Local and Cloud" in PS1
    assert "Stale loose target files to remove" in PS1
    assert "Stale target entries that will be removed" in PS1


def test_usb_only_mirror_mode_tracks_stale_entries_and_aborts_when_empty():
    start = PS1.index("if ($UsbOnly) {")
    end = PS1.index("} elseif ($Overlay -eq 'all') {", start)
    block = PS1[start:end]
    assert "$selectedEntries = $includedEntries" in block
    assert "if ($selectedEntries.Count -eq 0)" in block
    assert "No entries selected for USB mirror; nothing to do." in block
    assert "exit 0" in block
    assert "$selectedRelativePaths = @($selectedEntries | ForEach-Object { $_.RelativePath })" in block
    assert "Get-StaleTargetEntries -TargetRootValue $TargetRoot" in block
    assert "if ($mirrorMode)" in block


def test_all_overlay_uses_entry_jobs_and_loose_plan_without_root_mirror():
    start = PS1.index("} elseif ($Overlay -eq 'all') {")
    end = PS1.index("} else {", start)
    block = PS1[start:end]
    assert "foreach ($entry in $includedEntries)" in block
    assert "New-LooseMirrorPlan -Roots $looseRoots -TargetRootValue $TargetRoot" in block
    assert "-IncludeDeletions $mirrorMode" in block
    assert "Source = $Source" not in block
    assert "Source = $CloudSource" not in block
    assert "Get-StaleTargetEntries -TargetRootValue $TargetRoot" in block
    assert "Invoke-LoosePlanApply -Plan $loosePlan -TargetRootValue $TargetRoot" in PS1

def test_no_usb_is_excluded_and_include_flag_restores_it():
    assert ROOT_JOB_EXCLUDES in PS1
    assert "$noUsbExcludes = @($excludedEntries | ForEach-Object { $_.FullName })" in PS1
    assert "$selectedRelativePaths = @($includedEntries | ForEach-Object { $_.RelativePath })" in PS1
    assert "$IncludeNoUsb -or $_.NoUsb -ne $true" in PS1
    assert "-not $IncludeNoUsb -and $_.NoUsb -eq $true" in PS1
    assert "Entries with no_usb: true in meta.yaml are skipped" in PS1


def test_mode_launcher_cmd_files_call_fixed_modes_and_pause():
    expected = {
        "usb-mirror-all.cmd": "-Overlay all -Apply",
        "usb-mirror-local.cmd": "-Overlay local -Apply",
        "usb-mirror-cloud.cmd": "-Overlay cloud -Apply",
        "usb-mirror-usbonly.cmd": "-Overlay all -Apply -UsbOnly",
        "usb-mirror-analyze.cmd": "-Overlay all",
    }
    assert set(LAUNCHER_FILES) == set(expected)
    for name, flags in expected.items():
        content = LAUNCHER_FILES[name]
        assert "@echo off" in content
        assert "# Copyright" not in content
        assert "rem Copyright (c) 2026 Stefan Koelle" in content
        assert "rem Licensed under the MIT License" in content
        invocation = (
            'powershell -NoProfile -ExecutionPolicy Bypass -File '
            f'"%~dp0usb-mirror.ps1" {flags} %*'
        )
        assert invocation in content
        assert 'set "EXIT_CODE=%ERRORLEVEL%"' in content
        assert "\npause\n" in content
        assert "exit /b %EXIT_CODE%" in content
        assert content.index("pause") < content.index("exit /b %EXIT_CODE%")
        if name == "usb-mirror-analyze.cmd":
            assert "-Apply" not in content
        else:
            assert "-Apply" in content
