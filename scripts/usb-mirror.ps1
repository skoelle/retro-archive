# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
<#
.SYNOPSIS
Manual one-shot mirror of the retro archive to an exFAT USB drive on Windows.

.DESCRIPTION
Copy this script and usb-mirror.cmd to <archive-root>\_tools and double-click the .cmd,
or run this script with parameters. The default source is the parent folder of this
script. The default mode is a robocopy /L dry-run with an Apply? (y/N) prompt.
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
    [switch]$UsbOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-IgnoredName {
    param([string]$Name)
    return (
        $Name.StartsWith('_') -or
        $Name.StartsWith('.') -or
        $Name -eq '@eaDir' -or
        $Name -eq '#recycle'
    )
}

function Test-IsReparsePoint {
    param([System.IO.FileSystemInfo]$Item)
    return (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Get-RelativePath {
    param([string]$RootPath, [string]$PathValue)
    $rootFull = [System.IO.Path]::GetFullPath($RootPath)
    if ($rootFull.Length -gt 3) {
        $rootFull = $rootFull.TrimEnd('\')
    }
    $pathFull = [System.IO.Path]::GetFullPath($PathValue)
    $prefix = $rootFull.TrimEnd('\') + '\'
    if (-not $pathFull.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Path is outside the source root: $PathValue"
    }
    return $pathFull.Substring($prefix.Length)
}

function Test-MetaUsbTrue {
    param([string]$MetaPath)
    try {
        foreach ($line in [System.IO.File]::ReadLines($MetaPath)) {
            $trimmed = $line.TrimEnd()
            if ($trimmed -match '^usb:\s*true\s*(#.*)?$') {
                return $true
            }
        }
    } catch {
        Write-Warning "Cannot read ${MetaPath}: $($_.Exception.Message)"
    }
    return $false
}

function Get-ArchiveEntries {
    param([string]$RootPath, [string]$Location = 'local')
    $results = New-Object System.Collections.Generic.List[object]
    $pending = New-Object System.Collections.Generic.Stack[string]
    $pending.Push($RootPath)
    while ($pending.Count -gt 0) {
        $current = $pending.Pop()
        $children = @()
        try {
            $children = @([System.IO.Directory]::GetDirectories($current))
        } catch {
            Write-Warning "Cannot scan directory ${current}: $($_.Exception.Message)"
            continue
        }
        foreach ($childPath in ($children | Sort-Object)) {
            $childInfo = New-Object System.IO.DirectoryInfo($childPath)
            if (Test-IgnoredName $childInfo.Name) {
                continue
            }
            if (Test-IsReparsePoint $childInfo) {
                continue
            }
            $metaPath = Join-Path $childPath 'meta.yaml'
            $metaItem = Get-Item -LiteralPath $metaPath -ErrorAction SilentlyContinue
            if ($null -ne $metaItem -and -not $metaItem.PSIsContainer) {
                if (-not (Test-IsReparsePoint $metaItem)) {
                    $results.Add([pscustomobject]@{
                        FullName = $childPath
                        RelativePath = Get-RelativePath -RootPath $RootPath -PathValue $childPath
                        Location = $Location
                        Usb = Test-MetaUsbTrue -MetaPath $metaPath
                    })
                    continue
                }
            }
            $pending.Push($childPath)
        }
    }
    return $results.ToArray()
}

function Get-ArchiveRootExcludes {
    param([string]$SourceRoot)
    $excludes = New-Object System.Collections.Generic.List[string]
    $excludes.Add((Join-Path $SourceRoot '#recycle'))
    try {
        $children = @([System.IO.Directory]::GetDirectories($SourceRoot))
    } catch {
        Write-Warning "Cannot list archive root for exclusions: $($_.Exception.Message)"
        return $excludes.ToArray()
    }
    foreach ($childPath in ($children | Sort-Object)) {
        $childInfo = New-Object System.IO.DirectoryInfo($childPath)
        if ($childInfo.Name.StartsWith('_')) {
            $excludes.Add($childPath)
        }
    }
    return $excludes.ToArray()
}

function Get-DriveRootExcludes {
    param([string]$DriveRootValue)
    return @(
        (Join-Path $DriveRootValue 'System Volume Information'),
        (Join-Path $DriveRootValue '$RECYCLE.BIN')
    )
}

function Format-RobocopyResult {
    param([int]$Code, [bool]$DryRun)
    $mode = if ($DryRun) { 'dry-run' } else { 'apply' }
    if ($Code -ge 8) {
        $reasons = @()
        if ($Code -band 8) {
            $reasons += 'some files or directories could not be copied'
        }
        if ($Code -band 16) {
            $reasons += 'serious error'
        }
        if ($reasons.Count -eq 0) {
            $reasons += 'robocopy reported a failure'
        }
        return "Robocopy failed (exit code $Code, $mode): $($reasons -join '; ')."
    }
    if ($Code -eq 0) {
        return "Robocopy succeeded (exit code 0, $mode): no files copied or extra files found."
    }
    $parts = @()
    if ($Code -band 1) {
        $parts += 'files copied (or would be copied)'
    }
    if ($Code -band 2) {
        $parts += 'extra files or directories detected'
    }
    if ($Code -band 4) {
        $parts += 'mismatched files or directories detected'
    }
    return "Robocopy succeeded (exit code $Code, $mode): $($parts -join ', ')."
}

function Test-SourceLooksPopulated {
    param([string]$SourcePath, [bool]$HasEntries)
    if ($HasEntries) {
        return $true
    }
    return (Test-Path -LiteralPath (Join-Path $SourcePath '_inbound') -PathType Container)
}

function Test-DeleteSourceSafe {
    param([string]$SourcePath, [bool]$HasEntries)
    if ($HasEntries) {
        return $true
    }
    $inboundPath = Join-Path $SourcePath '_inbound'
    if (-not (Test-Path -LiteralPath $inboundPath -PathType Container)) {
        return $false
    }
    $inboundItems = @(Get-ChildItem -LiteralPath $inboundPath -Force -ErrorAction SilentlyContinue)
    return ($inboundItems.Count -gt 0)
}

function Assert-SafeSourceAndDrive {
    param(
        [string]$SourcePath,
        [string]$DriveRootValue,
        [bool]$SourcePopulated
    )
    if (-not (Test-Path -LiteralPath $SourcePath -PathType Container)) {
        throw "Source is not available: $SourcePath"
    }
    if (-not $SourcePopulated) {
        throw 'Source does not look like an archive root: _inbound or at least one entry with meta.yaml is required.'
    }
    if (-not (Test-Path -LiteralPath $DriveRootValue -PathType Container)) {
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

function Get-StaleTargetEntries {
    param([string]$TargetRootValue, [string[]]$SelectedRelativePaths)
    if (-not (Test-Path -LiteralPath $TargetRootValue -PathType Container)) {
        return @()
    }
    $selected = @($SelectedRelativePaths)
    $targetEntries = @(Get-ArchiveEntries -RootPath $TargetRootValue -Location 'target')
    return @($targetEntries | Where-Object { $selected -notcontains $_.RelativePath })
}

function Show-StaleTargetEntries {
    param([object[]]$StaleEntries)
    if ($StaleEntries.Count -eq 0) {
        return
    }
    Write-Host 'Stale target entries that would be removed with -Delete:'
    foreach ($entry in $StaleEntries) {
        Write-Host ("  " + $entry.RelativePath)
    }
}

function Remove-StaleTargetEntries {
    param([string]$TargetRootValue, [object[]]$StaleEntries)
    foreach ($entry in $StaleEntries) {
        $relative = Get-RelativePath -RootPath $TargetRootValue -PathValue $entry.FullName
        if ([string]::IsNullOrWhiteSpace($relative)) {
            continue
        }
        $item = Get-Item -LiteralPath $entry.FullName -ErrorAction SilentlyContinue
        if ($null -eq $item) {
            continue
        }
        if (Test-IsReparsePoint $item) {
            Write-Warning "Skipping reparse point while removing stale entry: $($entry.RelativePath)"
            continue
        }
        Write-Host ("Removing stale target entry: " + $relative)
        Remove-Item -LiteralPath $entry.FullName -Recurse -Force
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

function Invoke-RobocopyRun {
    param(
        [string]$SourcePath,
        [string]$DestinationPath,
        [string]$MarkerName,
        [string[]]$DirectoryExcludes,
        [bool]$MirrorMode,
        [bool]$ListOnly
    )
    $options = New-Object System.Collections.Generic.List[string]
    if ($MirrorMode) {
        $options.Add('/MIR')
    } else {
        $options.Add('/E')
    }
    foreach ($option in @('/FFT', '/XJ', '/R:1', '/W:1', '/DCOPY:T', '/COPY:DT', '/NP')) {
        $options.Add($option)
    }
    if ($DirectoryExcludes.Count -gt 0) {
        $options.Add('/XD')
        foreach ($excluded in $DirectoryExcludes) {
            $options.Add($excluded)
        }
    }
    $options.Add('/XF')
    $options.Add($MarkerName)
    if ($ListOnly) {
        $options.Add('/L')
    }
    $argumentArray = $options.ToArray()
    & robocopy.exe $SourcePath $DestinationPath @argumentArray | ForEach-Object { Write-Host $_ }
    $exitCode = $LASTEXITCODE
    Write-Host (Format-RobocopyResult -Code $exitCode -DryRun $ListOnly)
    return [int]$exitCode
}

function Invoke-MirrorPreview {
    param(
        [object[]]$Jobs,
        [string]$SourceRoot,
        [bool]$SourcePopulated,
        [string]$DriveRootValue,
        [string]$MarkerName,
        [bool]$MirrorMode
    )
    $failed = $false
    foreach ($job in $Jobs) {
        Assert-SafeToWrite -SourcePath $SourceRoot -DriveRootValue $DriveRootValue `
            -MarkerName $MarkerName -SourcePopulated $SourcePopulated
        if (-not (Test-Path -LiteralPath $job.Source -PathType Container)) {
            throw "Source is not available: $($job.Source)"
        }
        $code = Invoke-RobocopyRun -SourcePath $job.Source -DestinationPath $job.Destination `
            -MarkerName $MarkerName -DirectoryExcludes $job.DirectoryExcludes `
            -MirrorMode $MirrorMode -ListOnly $true
        if ($code -ge 8) {
            $failed = $true
        }
    }
    if ($failed) {
        throw 'Robocopy preview failed with exit code 8 or higher.'
    }
}

function Invoke-MirrorApply {
    param(
        [object[]]$Jobs,
        [string]$SourceRoot,
        [bool]$SourcePopulated,
        [bool]$DeleteSourceSafe,
        [string]$DriveRootValue,
        [string]$TargetRoot,
        [string]$MarkerName,
        [bool]$MirrorMode
    )
    if ($MirrorMode -and -not $DeleteSourceSafe) {
        throw '-Delete refused: source looks empty (no meta.yaml entries and an empty _inbound folder).'
    }
    if (-not (Test-Path -LiteralPath $TargetRoot -PathType Container)) {
        [System.IO.Directory]::CreateDirectory($TargetRoot) | Out-Null
    }
    $failed = $false
    foreach ($job in $Jobs) {
        Assert-SafeToWrite -SourcePath $SourceRoot -DriveRootValue $DriveRootValue `
            -MarkerName $MarkerName -SourcePopulated $SourcePopulated
        if (-not (Test-Path -LiteralPath $job.Source -PathType Container)) {
            throw "Source is not available: $($job.Source)"
        }
        if (-not (Test-Path -LiteralPath $job.Destination -PathType Container)) {
            [System.IO.Directory]::CreateDirectory($job.Destination) | Out-Null
        }
        $code = Invoke-RobocopyRun -SourcePath $job.Source -DestinationPath $job.Destination `
            -MarkerName $MarkerName -DirectoryExcludes $job.DirectoryExcludes `
            -MirrorMode $MirrorMode -ListOnly $false
        if ($code -ge 8) {
            $failed = $true
        }
    }
    return (-not $failed)
}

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
$hasEntries = $allEntries.Count -gt 0
$sourcePopulated = Test-SourceLooksPopulated -SourcePath $Source -HasEntries $hasEntries
if ($includeCloud -and $cloudEntries.Count -gt 0) {
    $sourcePopulated = $true
}
$deleteSourceSafe = $false
if ($Delete) {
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
if ($Delete -and -not $deleteSourceSafe) {
    throw '-Delete refused: source looks empty (no meta.yaml entries and an empty _inbound folder).'
}
Confirm-MarkerFile -DriveRootValue $DriveRoot -MarkerName $Marker
Assert-SafeToWrite -SourcePath $Source -DriveRootValue $DriveRoot `
    -MarkerName $Marker -SourcePopulated $sourcePopulated

$archiveRootExcludes = @(Get-ArchiveRootExcludes -SourceRoot $Source)
$cloudRootExcludes = @()
if ($includeCloud) {
    $cloudRootExcludes = @(Get-ArchiveRootExcludes -SourceRoot $CloudSource)
}
if ($Overlay -eq 'cloud') {
    $archiveRootExcludes = $cloudRootExcludes
}
$driveRootExcludes = @(Get-DriveRootExcludes -DriveRootValue $DriveRoot)
$alwaysExcludes = @('@eaDir')
$staleTargetEntries = @()

if ($UsbOnly) {
    $selectedEntries = @($allEntries | Where-Object { $_.Usb -eq $true })
    if ($selectedEntries.Count -eq 0) {
        Write-Host 'No entries with usb: true found; nothing to do.'
        exit 0
    }
    $jobs = @()
    foreach ($entry in $selectedEntries) {
        $destination = Join-Path $TargetRoot $entry.RelativePath
        $jobs += [pscustomobject]@{
            Source = $entry.FullName
            Destination = $destination
            DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)
        }
    }
} elseif ($Overlay -eq 'all' -and -not $Delete) {
    $jobs = @()
    if ($includeLocal) {
        $jobs += [pscustomobject]@{
            Source = $Source
            Destination = $TargetRoot
            DirectoryExcludes = @($archiveRootExcludes + $driveRootExcludes + $alwaysExcludes)
        }
    }
    if ($includeCloud) {
        $jobs += [pscustomobject]@{
            Source = $CloudSource
            Destination = $TargetRoot
            DirectoryExcludes = @($cloudRootExcludes + $driveRootExcludes + $alwaysExcludes)
        }
    }
} elseif ($Overlay -eq 'all' -and $Delete -and -not $UsbOnly) {
    $jobs = @()
    foreach ($entry in $allEntries) {
        $destination = Join-Path $TargetRoot $entry.RelativePath
        $jobs += [pscustomobject]@{
            Source = $entry.FullName
            Destination = $destination
            DirectoryExcludes = @($alwaysExcludes + $driveRootExcludes)
        }
    }
    $selectedRelativePaths = @($allEntries | ForEach-Object { $_.RelativePath })
    $staleTargetEntries = @(Get-StaleTargetEntries -TargetRootValue $TargetRoot `
        -SelectedRelativePaths $selectedRelativePaths)
} else {
    $primarySource = if ($Overlay -eq 'cloud') { $CloudSource } else { $Source }
    $jobs = @([pscustomobject]@{
        Source = $primarySource
        Destination = $TargetRoot
        DirectoryExcludes = @($archiveRootExcludes + $driveRootExcludes + $alwaysExcludes)
    })
}

Write-Host ("Overlay mode: $Overlay")
Write-Host 'Dry-run preview (robocopy /L):'
Invoke-MirrorPreview -Jobs $jobs -SourceRoot $Source -SourcePopulated $sourcePopulated `
    -DriveRootValue $DriveRoot -MarkerName $Marker -MirrorMode $false

if (-not $Apply) {
    $answer = (Read-Host 'Apply? (y/N)').Trim().ToLowerInvariant()
    if ($answer -ne 'y') {
        Write-Host 'Aborted; nothing was written.'
        exit 0
    }
}

if ($Delete) {
    Write-Host 'Delete preview (robocopy /MIR /L):'
    Invoke-MirrorPreview -Jobs $jobs -SourceRoot $Source -SourcePopulated $sourcePopulated `
        -DriveRootValue $DriveRoot -MarkerName $Marker -MirrorMode $true
    Show-StaleTargetEntries -StaleEntries $staleTargetEntries
    $answer = (Read-Host 'Delete extraneous files on the USB drive? (y/N)').Trim().ToLowerInvariant()
    if ($answer -ne 'y') {
        Write-Host 'Aborted; nothing was deleted or written.'
        exit 0
    }
}

$success = Invoke-MirrorApply -Jobs $jobs -SourceRoot $Source -SourcePopulated $sourcePopulated `
    -DeleteSourceSafe $deleteSourceSafe -DriveRootValue $DriveRoot -TargetRoot $TargetRoot `
    -MarkerName $Marker -MirrorMode $Delete
if (-not $success) {
    Write-Host 'Mirror finished with robocopy errors.'
    exit 1
}
if ($Delete -and $staleTargetEntries.Count -gt 0) {
    Remove-StaleTargetEntries -TargetRootValue $TargetRoot -StaleEntries $staleTargetEntries
}
Write-Host 'Mirror finished successfully.'
exit 0
