# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
<#
.SYNOPSIS
Manual one-shot mirror of the retro archive to an exFAT USB drive on Windows.

.DESCRIPTION
Copy this script and the usb-mirror-tool*.cmd launchers to <archive-root>\_tools and
double-click a launcher, or run this script with parameters. The default source is the
parent folder of this script. The default mode is a full mirror including deletions
after one analysis pass;
use -NoDelete for copy/update only. Entries with no_usb: true in meta.yaml are skipped
by default; pass -IncludeNoUsb to mirror them as well. With -Interactive the analysis
opens a review menu (entry lists for Local/Cloud copies and deletes, then one Apply
confirmation). Without -Apply and without -Interactive only the analysis is printed.
#>
[CmdletBinding()]
param(
    [string]$Source = '',
    [string]$CloudSource = '',
    [ValidateSet('all', 'local', 'cloud')]
    [string]$Overlay = 'all',
    [string]$Drive = '',
    [string]$Marker = '.retro-archive-usb',
    [string]$TargetFolder = 'RetroArchive',
    [switch]$Apply,
    [switch]$Delete,
    [switch]$NoDelete,
    [switch]$UsbOnly,
    [switch]$IncludeNoUsb,
    [switch]$Interactive,
    [int]$ScanWorkers = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Initialize-NativeHelpers {
    if (-not ('RetroArchiveNative' -as [type])) {
        $corePath = Join-Path $PSScriptRoot 'UsbMirrorCore.cs'
        if (-not (Test-Path -LiteralPath $corePath -PathType Leaf)) {
            throw "USB mirror core not found: $corePath"
        }
        Add-Type -Path $corePath -ReferencedAssemblies 'System.dll', 'System.Core.dll'
    }
}

function Get-ExtendedPath {
    param([string]$Path)
    Initialize-NativeHelpers
    return [RetroArchiveNative]::ToExtendedPath($Path)
}

function Join-PathValue {
    param([string]$BasePath, [string]$ChildPath)
    if ([string]::IsNullOrEmpty($ChildPath)) {
        return $BasePath
    }
    if ($BasePath.EndsWith('\')) {
        return $BasePath + $ChildPath
    }
    return $BasePath + '\' + $ChildPath
}

function Test-DirectoryPathExists {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return $false
    }
    return [System.IO.Directory]::Exists((Get-ExtendedPath $Path))
}

function Get-ArchiveEntries {
    param([string]$RootPath, [string]$Location = 'local')
    Initialize-NativeHelpers
    return [UsbMirrorCore]::DiscoverEntries($RootPath, $Location)
}

function Test-SourceLooksPopulated {
    param([string]$SourcePath, [bool]$HasEntries)
    if ($HasEntries) {
        return $true
    }
    return (Test-DirectoryPathExists (Join-PathValue -BasePath $SourcePath -ChildPath '_inbound'))
}

function Test-DeleteSourceSafe {
    param([string]$SourcePath, [bool]$HasEntries)
    if ($HasEntries) {
        return $true
    }
    $inboundPath = Join-PathValue -BasePath $SourcePath -ChildPath '_inbound'
    if (-not (Test-DirectoryPathExists $inboundPath)) {
        return $false
    }
    $inboundItems = @([System.IO.Directory]::GetFileSystemEntries((Get-ExtendedPath $inboundPath)))
    return ($inboundItems.Count -gt 0)
}

function Assert-SafeSourceAndDrive {
    param(
        [string]$SourcePath,
        [string]$DriveRootValue,
        [bool]$SourcePopulated
    )
    if (-not (Test-DirectoryPathExists $SourcePath)) {
        throw "Source is not available: $SourcePath"
    }
    if (-not $SourcePopulated) {
        throw 'Source does not look like an archive root: _inbound or at least one entry with meta.yaml is required.'
    }
    if (-not (Test-DirectoryPathExists $DriveRootValue)) {
        throw "USB drive does not exist: $DriveRootValue"
    }
}

function Assert-MarkerFile {
    param(
        [string]$DriveRootValue,
        [string]$MarkerName
    )
    $markerPath = Join-Path $DriveRootValue $MarkerName
    if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
        throw "USB marker file not found: $markerPath. Refusing to write."
    }
}

function Confirm-MarkerFile {
    param(
        [string]$DriveRootValue,
        [string]$MarkerName
    )
    $markerPath = Join-Path $DriveRootValue $MarkerName
    if (Test-Path -LiteralPath $markerPath -PathType Leaf) {
        return
    }
    if (Test-Path -LiteralPath $markerPath) {
        throw "USB marker path exists but is not a file: $markerPath. Refusing to write."
    }
    $answer = (Read-Host "Marker file not found: $markerPath. Create it? (y/N)").Trim().ToLowerInvariant()
    if ($answer -ne 'y') {
        throw "USB marker file not found: $markerPath. Refusing to write."
    }
    $stream = $null
    try {
        $stream = [System.IO.File]::Open(
            $markerPath,
            [System.IO.FileMode]::CreateNew,
            [System.IO.FileAccess]::Write,
            [System.IO.FileShare]::None)
    } catch {
        throw "Cannot create USB marker file ${markerPath}: $($_.Exception.Message)"
    } finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
    }
    Write-Host "Created USB marker file: $markerPath"
}

function Assert-SafeToWrite {
    param(
        [string]$SourcePath,
        [string]$DriveRootValue,
        [string]$MarkerName,
        [bool]$SourcePopulated
    )
    Assert-SafeSourceAndDrive -SourcePath $SourcePath -DriveRootValue $DriveRootValue `
        -SourcePopulated $SourcePopulated
    Assert-MarkerFile -DriveRootValue $DriveRootValue -MarkerName $MarkerName
}

function Get-NormalizedDirectoryPath {
    param([string]$PathValue)
    $full = [System.IO.Path]::GetFullPath($PathValue)
    if ($full.Length -gt 3) {
        return $full.TrimEnd('\')
    }
    return $full
}

function Assert-TargetDisjoint {
    param(
        [string]$SourcePath,
        [string]$TargetPath
    )
    $sourceFull = Get-NormalizedDirectoryPath -PathValue $SourcePath
    $targetFull = Get-NormalizedDirectoryPath -PathValue $TargetPath
    $sourceRoot = [System.IO.Path]::GetPathRoot($sourceFull)
    $targetRoot = [System.IO.Path]::GetPathRoot($targetFull)
    if ($sourceRoot -and $targetRoot -and
        $sourceRoot.TrimEnd('\') -ieq $targetRoot.TrimEnd('\')) {
        throw "Refusing to mirror: target drive is the same drive as the source ($targetRoot)."
    }
    $sourcePrefix = $sourceFull.TrimEnd('\') + '\'
    $targetPrefix = $targetFull.TrimEnd('\') + '\'
    if ($sourceFull -ieq $targetFull -or
        $sourceFull.StartsWith($targetPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        $targetFull.StartsWith($sourcePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing to mirror: target and source paths overlap.'
    }
}

function Assert-TargetFolderName {
    param([string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name)) {
        throw 'Target folder must not be empty.'
    }
    $value = $Name.Trim()
    if ($value -eq '.' -or $value -eq '..' -or $value.Contains('..')) {
        throw "Target folder must be a simple folder name without '..' (got '$Name')."
    }
    if ($value -notmatch '^[A-Za-z0-9][A-Za-z0-9._ -]*$' -or $value -match '[. ]$') {
        throw "Target folder must be a simple folder name without path separators, wildcards or invalid characters (got '$Name')."
    }
    $baseName = $value.Split('.')[0]
    if ($baseName -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') {
        throw "Target folder must not use a reserved Windows device name (got '$Name')."
    }
    return $value
}

function Normalize-DriveRoot {
    param([string]$DriveValue)
    if ([string]::IsNullOrWhiteSpace($DriveValue)) {
        throw 'Drive letter must not be empty.'
    }
    $value = $DriveValue.Trim().TrimEnd('\')
    if ($value.EndsWith(':')) {
        $value = $value.Substring(0, $value.Length - 1)
    }
    if ($value -notmatch '^[A-Za-z]$') {
        throw "Drive must be a single drive letter such as E or E: (got '$DriveValue')."
    }
    return ($value.ToUpperInvariant() + ':\')
}

function Assert-CloudSource {
    param([string]$LocalSourcePath, [string]$CloudSourcePath, [bool]$Required)
    $cloudExists = Test-Path -LiteralPath $CloudSourcePath -PathType Container
    if (-not $cloudExists) {
        if ($Required) {
            throw "Cloud source is not available: $CloudSourcePath. Pass -CloudSource <path> or use -Overlay local."
        }
        return $false
    }
    $localFull = Get-NormalizedDirectoryPath -PathValue $LocalSourcePath
    $cloudFull = Get-NormalizedDirectoryPath -PathValue $CloudSourcePath
    if ($localFull -ieq $cloudFull) {
        throw 'Local and cloud source must be different directories.'
    }
    $localPrefix = $localFull.TrimEnd('\') + '\'
    $cloudPrefix = $cloudFull.TrimEnd('\') + '\'
    if ($localFull.StartsWith($cloudPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        $cloudFull.StartsWith($localPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Local and cloud source paths must not overlap.'
    }
    return $true
}

function Assert-NoEntryConflicts {
    param([object[]]$Entries)
    $duplicates = @($Entries | Group-Object -Property RelativePath | Where-Object { $_.Count -gt 1 })
    if ($duplicates.Count -gt 0) {
        $paths = @($duplicates | ForEach-Object { $_.Name } | Sort-Object)
        throw ("Entry path exists in both Local and Cloud; resolve conflicts before mirroring: " + ($paths -join ', '))
    }
}

function Format-Bytes {
    param([int64]$Bytes)
    $value = $Bytes
    if ($value -lt 0) {
        $value = 0
    }
    if ($value -ge 1GB) {
        return ('{0:N2} GB' -f ($value / 1GB))
    }
    if ($value -ge 1MB) {
        return ('{0:N1} MB' -f ($value / 1MB))
    }
    if ($value -ge 1KB) {
        return ('{0:N0} KB' -f ($value / 1KB))
    }
    return ("$value B")
}

function Show-EntryList {
    param(
        [string]$Title,
        [object[]]$Rows
    )
    $list = @($Rows)
    if ($list.Count -eq 0) {
        Write-Host ("{0}: none." -f $Title)
        return
    }
    $pageSize = 25
    $index = 0
    while ($index -lt $list.Count) {
        $pageEnd = [Math]::Min($index + $pageSize, $list.Count)
        Write-Host ("{0} ({1}-{2} of {3}):" -f $Title, ($index + 1), $pageEnd, $list.Count)
        for ($i = $index; $i -lt $pageEnd; $i++) {
            $row = $list[$i]
            $reason = ''
            if ($row.PSObject.Properties.Name -contains 'Reason' -and $row.Reason) {
                $reason = " [" + $row.Reason + "]"
            }
            $sizeText = Format-Bytes ([int64]$row.Bytes)
            Write-Host ("  " + $row.RelativePath + " (" + $row.FileCount + " files, " +
                $sizeText + ")" + $reason)
        }
        $index = $pageEnd
        if ($index -lt $list.Count) {
            $more = Read-Host 'Press Enter for next page, Q to go back'
            if ($more -and $more.Trim().ToLowerInvariant() -eq 'q') {
                break
            }
        }
    }
}

function Format-SizeGB {
    param($Bytes)
    if ($null -eq $Bytes) {
        return 'n/a'
    }
    return ('{0:N1} GB' -f ([double]$Bytes / 1GB))
}

function Get-EligibleDriveIds {
    param([string]$SourcePath)
    $systemDrive = $env:SystemDrive
    if (-not [string]::IsNullOrWhiteSpace($systemDrive)) {
        $systemDrive = $systemDrive.TrimEnd('\')
    }
    $sourceRoot = [System.IO.Path]::GetPathRoot($SourcePath)
    if (-not [string]::IsNullOrWhiteSpace($sourceRoot)) {
        $sourceRoot = $sourceRoot.TrimEnd('\')
    }
    $query = 'SELECT DeviceID FROM Win32_LogicalDisk WHERE (DriveType = 2 OR DriveType = 3)'
    $disks = @(Get-CimInstance -Query $query)
    return @($disks |
        Where-Object {
            $_.DeviceID -ine $systemDrive -and
            $_.DeviceID -ine $sourceRoot
        } |
        Sort-Object DeviceID |
        ForEach-Object { $_.DeviceID })
}

function Get-MarkerDriveIds {
    param(
        [string[]]$DeviceIds,
        [string]$MarkerName
    )
    $matches = New-Object System.Collections.Generic.List[string]
    foreach ($deviceId in $DeviceIds) {
        $markerPath = Join-Path ($deviceId + '\') $MarkerName
        if (Test-Path -LiteralPath $markerPath -PathType Leaf) {
            $matches.Add($deviceId)
        }
    }
    return $matches.ToArray()
}

function Get-DriveDiskDetails {
    param([string[]]$DeviceIds)
    $conditions = New-Object System.Collections.Generic.List[string]
    foreach ($deviceId in $DeviceIds) {
        $escaped = $deviceId.Replace("'", "''")
        $conditions.Add("DeviceID = '$escaped'")
    }
    if ($conditions.Count -eq 0) {
        return @()
    }
    $query = 'SELECT DeviceID,VolumeName,FileSystem,Size,FreeSpace FROM Win32_LogicalDisk WHERE (' +
        ($conditions.ToArray() -join ' OR ') + ') AND (DriveType = 2 OR DriveType = 3)'
    return @(Get-CimInstance -Query $query | Sort-Object DeviceID)
}

function Get-DriveCandidates {
    param(
        [string]$SourcePath,
        [string]$MarkerName,
        [string[]]$DeviceIds = @()
    )
    if ($DeviceIds.Count -eq 0) {
        $DeviceIds = @(Get-EligibleDriveIds -SourcePath $SourcePath)
    }
    $disks = @(Get-DriveDiskDetails -DeviceIds $DeviceIds)
    $candidates = New-Object System.Collections.Generic.List[object]
    foreach ($disk in $disks) {
        $driveRoot = $disk.DeviceID + '\'
        $markerPath = Join-Path $driveRoot $MarkerName
        $candidates.Add([pscustomobject]@{
            Letter = $disk.DeviceID.TrimEnd(':')
            VolumeName = $disk.VolumeName
            FileSystem = $disk.FileSystem
            Size = $disk.Size
            FreeSpace = $disk.FreeSpace
            HasMarker = (Test-Path -LiteralPath $markerPath -PathType Leaf)
        })
    }
    return $candidates.ToArray()
}

function Show-DriveCandidates {
    param(
        [object[]]$Candidates,
        [string]$Header = 'Available local drives:'
    )
    Write-Host $Header
    Write-Host ("  {0,-7} {1,-20} {2,-10} {3,-12} {4,-12} {5}" -f `
        'Letter', 'VolumeName', 'FileSystem', 'Size', 'Free', 'Marker')
    foreach ($candidate in $Candidates) {
        $volumeName = $candidate.VolumeName
        if ([string]::IsNullOrWhiteSpace($volumeName)) {
            $volumeName = '-'
        }
        $fileSystem = $candidate.FileSystem
        if ([string]::IsNullOrWhiteSpace($fileSystem)) {
            $fileSystem = '-'
        }
        $markerText = if ($candidate.HasMarker) { 'yes' } else { 'no' }
        Write-Host ("  {0,-7} {1,-20} {2,-10} {3,-12} {4,-12} {5}" -f `
            $candidate.Letter, $volumeName, $fileSystem, (Format-SizeGB $candidate.Size), `
            (Format-SizeGB $candidate.FreeSpace), $markerText)
    }
}

Initialize-NativeHelpers

if ([string]::IsNullOrWhiteSpace($Source)) {
    if ([string]::IsNullOrWhiteSpace($PSScriptRoot)) {
        throw 'Cannot determine the script folder; pass -Source explicitly.'
    }
    $scriptFolder = (Get-Item -LiteralPath $PSScriptRoot).FullName
    $Source = Split-Path -Parent $scriptFolder
    if ([string]::IsNullOrWhiteSpace($Source)) {
        throw 'Cannot determine the archive root; pass -Source explicitly.'
    }
}
if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
    throw "Source directory does not exist: $Source"
}
$Source = [System.IO.Path]::GetFullPath((Get-Item -LiteralPath $Source).FullName)
if ($Source.Length -gt 3) {
    $Source = $Source.TrimEnd('\')
}

$Overlay = $Overlay.Trim().ToLowerInvariant()
if ($Delete -and $NoDelete) {
    throw '-Delete and -NoDelete cannot be combined.'
}
$mirrorMode = (-not $NoDelete)
$includeLocal = ($Overlay -eq 'all' -or $Overlay -eq 'local')
$includeCloud = ($Overlay -eq 'all' -or $Overlay -eq 'cloud')
if ([string]::IsNullOrWhiteSpace($CloudSource)) {
    $sourceParent = Split-Path -Parent $Source
    $CloudSource = Join-Path $sourceParent 'Dropbox\RetroArchive'
}
$CloudSource = [System.IO.Path]::GetFullPath($CloudSource)
if ($CloudSource.Length -gt 3) {
    $CloudSource = $CloudSource.TrimEnd('\')
}
$cloudAvailable = Assert-CloudSource -LocalSourcePath $Source -CloudSourcePath $CloudSource `
    -Required $includeCloud

if ([string]::IsNullOrWhiteSpace($Marker)) {
    throw 'Marker name must not be empty.'
}
$Marker = $Marker.Trim()
if ($Marker -notmatch '^[A-Za-z0-9._-]+$' -or $Marker -eq '.' -or $Marker -eq '..') {
    throw 'Marker must be a simple file name without path separators or wildcards.'
}

$TargetFolder = Assert-TargetFolderName -Name $TargetFolder

if ([string]::IsNullOrWhiteSpace($Drive)) {
    $eligibleDriveIds = @(Get-EligibleDriveIds -SourcePath $Source)
    if ($eligibleDriveIds.Count -eq 0) {
        Write-Host 'No eligible local drives found (fixed/removable only; network, system and source drives are hidden).'
        exit 1
    }
    $markerDriveIds = @(Get-MarkerDriveIds -DeviceIds $eligibleDriveIds -MarkerName $Marker)
    $candidatesToQuery = $eligibleDriveIds
    $header = 'Available local drives:'
    if ($markerDriveIds.Count -eq 1) {
        $candidatesToQuery = $markerDriveIds
        $header = 'Available local drive (marker drive only; other drives were not queried):'
    }
    $driveCandidates = @(Get-DriveCandidates -SourcePath $Source -MarkerName $Marker -DeviceIds $candidatesToQuery)
    Show-DriveCandidates -Candidates $driveCandidates -Header $header
    $markerCandidates = @($driveCandidates | Where-Object { $_.HasMarker -eq $true })
    $suggestedDrive = ''
    if ($markerCandidates.Count -eq 1) {
        $suggestedDrive = $markerCandidates[0].Letter
    }
    $promptText = 'USB drive letter'
    if ($suggestedDrive -ne '') {
        $promptText = "USB drive letter [$suggestedDrive]"
    }
    $Drive = Read-Host $promptText
    if ([string]::IsNullOrWhiteSpace($Drive) -and $suggestedDrive -ne '') {
        $Drive = $suggestedDrive
    }
}
$DriveRoot = Normalize-DriveRoot -DriveValue $Drive
if (-not (Test-Path -LiteralPath $DriveRoot -PathType Container)) {
    throw "USB drive does not exist: $DriveRoot"
}
$TargetRoot = Join-Path $DriveRoot $TargetFolder
Assert-TargetDisjoint -SourcePath $Source -TargetPath $TargetRoot
if ($includeCloud) {
    Assert-TargetDisjoint -SourcePath $CloudSource -TargetPath $TargetRoot
}

Write-Host 'Checking archive sources...'
$localEntries = @()
if ($includeLocal) {
    $localEntries = @(Get-ArchiveEntries -RootPath $Source -Location 'local')
}
$cloudEntries = @()
if ($includeCloud) {
    $cloudEntries = @(Get-ArchiveEntries -RootPath $CloudSource -Location 'cloud')
}
$allEntries = @($localEntries + $cloudEntries)
if ($includeLocal -and $includeCloud) {
    Assert-NoEntryConflicts -Entries $allEntries
}
$includedEntries = @($allEntries | Where-Object { $IncludeNoUsb -or $_.NoUsb -ne $true })
$excludedEntries = @($allEntries | Where-Object { -not $IncludeNoUsb -and $_.NoUsb -eq $true })
$hasEntries = $allEntries.Count -gt 0
$sourcePopulated = Test-SourceLooksPopulated -SourcePath $Source -HasEntries $hasEntries
if ($Overlay -eq 'cloud') {
    $sourcePopulated = ($cloudEntries.Count -gt 0)
} elseif ($includeCloud -and $cloudEntries.Count -gt 0) {
    $sourcePopulated = $true
}
$deleteSourceSafe = $false
if ($mirrorMode) {
    if ($includeLocal) {
        $deleteSourceSafe = Test-DeleteSourceSafe -SourcePath $Source -HasEntries $hasEntries
    } else {
        $deleteSourceSafe = $hasEntries
    }
}

Assert-SafeSourceAndDrive -SourcePath $Source -DriveRootValue $DriveRoot `
    -SourcePopulated $sourcePopulated
if ($includeCloud -and -not $cloudAvailable) {
    throw "Cloud source is not available: $CloudSource"
}
if ($mirrorMode -and -not $deleteSourceSafe) {
    throw 'Mirror refused: source looks empty (no meta.yaml entries and an empty _inbound folder).'
}
Confirm-MarkerFile -DriveRootValue $DriveRoot -MarkerName $Marker
Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot `
    -MarkerName $Marker -SourcePopulated $sourcePopulated

if ($UsbOnly -and $includedEntries.Count -eq 0) {
    Write-Host 'No entries selected for USB mirror; nothing to do.'
    exit 0
}

$modeLabel = if ($mirrorMode) { 'mirror (copy/update + delete)' } else { 'copy/update only' }
Write-Host ("Analyzing overlay: $Overlay; mode: $modeLabel")

$workerCount = $ScanWorkers
if ($workerCount -lt 1) {
    $workerCount = [Math]::Min(4, [Environment]::ProcessorCount)
}
$options = New-Object UsbMirrorOptions
$options.Source = $Source
$options.CloudSource = $CloudSource
$options.TargetRoot = $TargetRoot
$options.IncludeLocal = [bool]$includeLocal
$options.IncludeCloud = [bool]$includeCloud
$options.IncludeNoUsb = [bool]$IncludeNoUsb
$options.UsbOnly = [bool]$UsbOnly
$options.MirrorMode = [bool]$mirrorMode
$options.ScanWorkers = $workerCount
if ($includeLocal) {
    $options.LocalEntries = [UsbMirrorEntryInfo[]]$localEntries
}
if ($includeCloud) {
    $options.CloudEntries = [UsbMirrorEntryInfo[]]$cloudEntries
}
$plan = [UsbMirrorCore]::Analyze($options)
$copyLocalRows = @($plan.CopyLocalRows)
$copyCloudRows = @($plan.CopyCloudRows)
$deleteRowsSorted = @($plan.DeleteRows)
$copyLocalFiles = $plan.CopyLocalFiles
$copyLocalBytes = [int64]$plan.CopyLocalBytes
$copyCloudFiles = $plan.CopyCloudFiles
$copyCloudBytes = [int64]$plan.CopyCloudBytes
$totalCopyFiles = $plan.TotalCopyFiles
$totalCopyBytes = [int64]$plan.TotalCopyBytes
$totalDeleteFiles = $plan.TotalDeleteFiles
$totalDeleteBytes = [int64]$plan.TotalDeleteBytes
$copyRowsCount = $copyLocalRows.Count + $copyCloudRows.Count
$excludedCount = $plan.ExcludedCount
$scanWarnings = $plan.ScanWarnings
$freeKnown = $false
$freeBytes = [int64]0
try {
    $driveInfo = New-Object System.IO.DriveInfo($DriveRoot)
    if ($driveInfo.IsReady) {
        $freeBytes = [int64]$driveInfo.AvailableFreeSpace
        $freeKnown = $true
    }
} catch {
    Write-Warning "Cannot read free space for ${DriveRoot}: $($_.Exception.Message)"
}
$deleteBytesForSpace = if ($mirrorMode) { $totalDeleteBytes } else { [int64]0 }
$spaceOk = $true
if ($freeKnown -and $totalCopyBytes -gt ($freeBytes + $deleteBytesForSpace)) {
    $spaceOk = $false
}

Write-Host ''
Write-Host '=== USB mirror analysis ==='
if ($excludedCount -gt 0 -and -not $IncludeNoUsb) {
    Write-Host ("Skipped by no_usb: {0} entries (use -IncludeNoUsb to include)" -f $excludedCount)
}
Write-Host ("Copy Local: {0} entries, {1} files, {2}" -f $copyLocalRows.Count, $copyLocalFiles, (Format-Bytes $copyLocalBytes))
Write-Host ("Copy Cloud: {0} entries, {1} files, {2}" -f $copyCloudRows.Count, $copyCloudFiles, (Format-Bytes $copyCloudBytes))
Write-Host ("Delete: {0} entries, {1} files, {2}" -f $deleteRowsSorted.Count, $totalDeleteFiles, (Format-Bytes $totalDeleteBytes))
if ($freeKnown) {
    $projected = $freeBytes + $deleteBytesForSpace - $totalCopyBytes
    Write-Host ("USB free: {0}; projected after delete/copy: {1}" -f (Format-Bytes $freeBytes), (Format-Bytes $projected))
} else {
    Write-Host 'USB free: unknown'
}
if (-not $spaceOk) {
    Write-Host 'WARNING: not enough free space even after deletions; Apply is disabled.'
}
if ($scanWarnings -gt 0) {
    Write-Host ("Scan warnings: {0}" -f $scanWarnings)
}

$nothingToDo = ($copyRowsCount -eq 0 -and $deleteRowsSorted.Count -eq 0)
if ($nothingToDo) {
    Write-Host 'No changes to apply.'
    exit 0
}

$shouldApply = $false
if ($Interactive) {
    while (-not $shouldApply) {
        Write-Host ''
        $choice = Read-Host 'Actions: [L] Copy Local, [C] Copy Cloud, [D] Delete, [A] Apply, [Q] Cancel'
        $cleanChoice = ''
        if ($null -ne $choice) {
            $cleanChoice = $choice.Trim().ToLowerInvariant()
        }
        if ($cleanChoice -eq 'l') {
            Show-EntryList -Title 'Copy Local' -Rows $copyLocalRows
        } elseif ($cleanChoice -eq 'c') {
            Show-EntryList -Title 'Copy Cloud' -Rows $copyCloudRows
        } elseif ($cleanChoice -eq 'd') {
            Show-EntryList -Title 'Delete' -Rows $deleteRowsSorted
        } elseif ($cleanChoice -eq 'a') {
            if (-not $spaceOk) {
                Write-Host 'ERROR: not enough free space even after deletions; nothing was applied.'
                continue
            }
            $question = if ($mirrorMode) {
                "Apply {0} copy entries ({1}) and {2} delete entries ({3})? (y/N)" -f $copyRowsCount, $totalCopyFiles, $deleteRowsSorted.Count, $totalDeleteFiles
            } else {
                "Apply {0} copy entries ({1})? (y/N)" -f $copyRowsCount, $totalCopyFiles
            }
            $answer = (Read-Host $question).Trim().ToLowerInvariant()
            if ($answer -eq 'y' -or $answer -eq 'yes') {
                $shouldApply = $true
            } else {
                Write-Host 'Apply cancelled.'
            }
        } elseif ($cleanChoice -eq 'q') {
            Write-Host 'Aborted; nothing was written.'
            exit 0
        } else {
            Write-Host 'Unknown choice.'
        }
    }
} elseif ($Apply) {
    if (-not $spaceOk) {
        Write-Host 'ERROR: not enough free space even after deletions; nothing was applied.'
        exit 1
    }
    $shouldApply = $true
} else {
    Write-Host 'Analysis only; nothing was written. Use -Apply or -Interactive to write.'
    exit 0
}

if (-not $shouldApply) {
    exit 0
}

Write-Host 'Applying mirror...'
try {
    $applyResult = $plan.Apply()
} catch {
    Write-Host ("ERROR during mirror apply: " + $_.Exception.Message)
    exit 1
}
if ($applyResult.TimestampWarnings -gt 0) {
    Write-Host ("Timestamp warnings: {0} files copied without exact timestamp." -f $applyResult.TimestampWarnings)
}
if ($applyResult.DeleteFailures -gt 0) {
    Write-Host 'Mirror finished with delete errors.'
}
if ($applyResult.FolderFailures -gt 0) {
    Write-Host ("Mirror finished with folder errors: {0} folders could not be created." -f $applyResult.FolderFailures)
}
if ($applyResult.CopyFailures -gt 0) {
    Write-Host ("Mirror finished with copy errors: {0} of {1} files failed." -f $applyResult.CopyFailures, $applyResult.TotalCopyFiles)
}
if ($applyResult.DeleteFailures -gt 0 -or $applyResult.FolderFailures -gt 0 -or $applyResult.CopyFailures -gt 0) {
    exit 1
}
Write-Host 'Mirror finished successfully.'
exit 0
