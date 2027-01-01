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
    [switch]$Interactive
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:ScanWarnings = 0
$script:TimestampWarnings = 0
$script:ExFatMinTimestamp = [datetime]::new(1980, 1, 2, 0, 0, 0, [System.DateTimeKind]::Utc)
$script:ExFatMaxTimestamp = [datetime]::new(2107, 12, 30, 0, 0, 0, [System.DateTimeKind]::Utc)

function Format-PathForDisplay {
    param([string]$Value)
    if ($null -eq $Value) {
        return ''
    }
    return $Value.Replace("`r", '\r').Replace("`n", '\n').Replace("`t", '\t')
}

function Initialize-NativeHelpers {
    if (-not ('RetroArchiveNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
public static class RetroArchiveNative {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool DeleteFileW(string lpFileName);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool RemoveDirectoryW(string lpPathName);
    [DllImport("mpr.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int WNetGetConnectionW(string lpLocalName, StringBuilder lpRemoteName, ref int lpnLength);

    private static readonly Dictionary<string, string> DriveUncCache = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    private static string GetMappedDriveUnc(string path) {
        if (path.Length < 2 || path[1] != ':' || !char.IsLetter(path[0])) {
            return null;
        }
        string drive = path.Substring(0, 2);
        string cached;
        lock (DriveUncCache) {
            if (!DriveUncCache.TryGetValue(drive, out cached)) {
                StringBuilder buffer = new StringBuilder(1024);
                int length = buffer.Capacity;
                int result = WNetGetConnectionW(drive, buffer, ref length);
                cached = result == 0 ? buffer.ToString() : "";
                DriveUncCache[drive] = cached;
            }
        }
        return string.IsNullOrEmpty(cached) ? null : cached;
    }

    public static string ToExtendedPath(string path) {
        if (string.IsNullOrEmpty(path)) {
            return path;
        }
        if (path.StartsWith("\\\\?\\")) {
            return path;
        }
        if (path.StartsWith("\\\\")) {
            return "\\\\?\\UNC\\" + path.Substring(2);
        }
        string mapped = GetMappedDriveUnc(path);
        if (mapped != null) {
            string rest = path.Substring(2);
            if (rest.StartsWith("\\")) {
                rest = rest.Substring(1);
            }
            return "\\\\?\\UNC\\" + mapped.TrimStart('\\') + (rest.Length > 0 ? "\\" + rest : "");
        }
        return "\\\\?\\" + path;
    }

    private static void ClearBlockingAttributes(string extendedPath) {
        try {
            FileAttributes attrs = File.GetAttributes(extendedPath);
            FileAttributes blocking = FileAttributes.ReadOnly | FileAttributes.Hidden | FileAttributes.System;
            if ((attrs & blocking) != 0) {
                File.SetAttributes(extendedPath, attrs & ~blocking);
            }
        } catch {
        }
    }

    public static bool CopyFileDataOnly(string source, string destination, long lastWriteTicks, bool setTimestamp) {
        string sourcePath = ToExtendedPath(source);
        string destinationPath = ToExtendedPath(destination);
        if (File.Exists(destinationPath)) {
            ClearBlockingAttributes(destinationPath);
        }
        using (var src = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read, 1048576, FileOptions.SequentialScan))
        using (var dst = new FileStream(destinationPath, FileMode.Create, FileAccess.Write, FileShare.None, 1048576, FileOptions.SequentialScan)) {
            src.CopyTo(dst, 1048576);
        }
        if (setTimestamp) {
            DateTime target = new DateTime(lastWriteTicks, DateTimeKind.Utc);
            DateTime min = new DateTime(1980, 1, 2, 0, 0, 0, DateTimeKind.Utc);
            DateTime max = new DateTime(2107, 12, 30, 0, 0, 0, DateTimeKind.Utc);
            if (target < min) {
                target = min;
            } else if (target > max) {
                target = max;
            }
            try {
                File.SetLastWriteTimeUtc(destinationPath, target);
                return true;
            } catch {
                return false;
            }
        }
        return true;
    }

    public static bool DeleteFileForce(string path) {
        string extended = ToExtendedPath(path);
        if (!File.Exists(extended)) {
            return true;
        }
        ClearBlockingAttributes(extended);
        if (DeleteFileW(extended)) {
            return true;
        }
        int code = Marshal.GetLastWin32Error();
        if (code == 2 || code == 3) {
            return true;
        }
        throw new IOException("Win32 error " + code);
    }

    private static void DeleteDirectoryTree(string extendedPath) {
        string[] files = Directory.GetFiles(extendedPath);
        foreach (string file in files) {
            if (!DeleteFileW(file)) {
                int code = Marshal.GetLastWin32Error();
                if (code != 2 && code != 3) {
                    ClearBlockingAttributes(file);
                    if (!DeleteFileW(file)) {
                        int retryCode = Marshal.GetLastWin32Error();
                        if (retryCode != 2 && retryCode != 3) {
                            throw new IOException("Win32 error " + retryCode + " deleting " + file);
                        }
                    }
                }
            }
        }
        string[] directories = Directory.GetDirectories(extendedPath);
        foreach (string directory in directories) {
            DeleteDirectoryTree(directory);
            ClearBlockingAttributes(directory);
            if (!RemoveDirectoryW(directory)) {
                int code = Marshal.GetLastWin32Error();
                if (code != 2 && code != 3) {
                    throw new IOException("Win32 error " + code + " removing " + directory);
                }
            }
        }
    }

    public static bool DeleteDirectoryForce(string path) {
        string extended = ToExtendedPath(path);
        if (!Directory.Exists(extended)) {
            return true;
        }
        DeleteDirectoryTree(extended);
        ClearBlockingAttributes(extended);
        if (!RemoveDirectoryW(extended)) {
            int code = Marshal.GetLastWin32Error();
            if (code != 2 && code != 3) {
                throw new IOException("Win32 error " + code);
            }
        }
        return true;
    }
}
'@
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

function Get-ParentPathValue {
    param([string]$Path)
    $index = $Path.LastIndexOf('\')
    if ($index -lt 0) {
        return ''
    }
    if ($index -eq 2 -and $Path.Length -ge 3 -and $Path[1] -eq ':') {
        return $Path.Substring(0, 3)
    }
    return $Path.Substring(0, $index)
}

function Test-FilePathExists {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return $false
    }
    return [System.IO.File]::Exists((Get-ExtendedPath $Path))
}

function Test-DirectoryPathExists {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return $false
    }
    return [System.IO.Directory]::Exists((Get-ExtendedPath $Path))
}

function Get-FileInfoSafe {
    param([string]$Path)
    try {
        $info = New-Object System.IO.FileInfo((Get-ExtendedPath $Path))
        if ($info.Exists) {
            return $info
        }
    } catch {
    }
    return $null
}

function Get-MirrorTimestamp {
    param([datetime]$Value)
    $utc = $Value.ToUniversalTime()
    if ($utc -lt $script:ExFatMinTimestamp) {
        return $script:ExFatMinTimestamp
    }
    if ($utc -gt $script:ExFatMaxTimestamp) {
        return $script:ExFatMaxTimestamp
    }
    return $utc
}

function Copy-FileDataOnly {
    param(
        [string]$Source,
        [string]$Destination,
        [object]$LastWriteTimeUtc = $null
    )
    try {
        Initialize-NativeHelpers
        $parent = Get-ParentPathValue -Path $Destination
        if (-not (Test-DirectoryPathExists $parent)) {
            [System.IO.Directory]::CreateDirectory((Get-ExtendedPath $parent)) | Out-Null
        }
    } catch {
        Write-Warning ("Cannot prepare copy " + (Format-PathForDisplay $Source) + " -> " +
            (Format-PathForDisplay $Destination) + ": " + $_.Exception.Message)
        return $false
    }
    $setTimestamp = $false
    $ticks = [int64]0
    try {
        if ($LastWriteTimeUtc -is [datetime]) {
            $ticks = (Get-MirrorTimestamp ([datetime]$LastWriteTimeUtc)).Ticks
            $setTimestamp = $true
        } else {
            $info = New-Object System.IO.FileInfo((Get-ExtendedPath $Source))
            if (-not $info.Exists) {
                throw "source file not found: $Source"
            }
            $ticks = (Get-MirrorTimestamp ([datetime]$info.LastWriteTimeUtc)).Ticks
            $setTimestamp = $true
        }
    } catch {
        Write-Warning ("Cannot read source metadata " + (Format-PathForDisplay $Source) +
            ": " + $_.Exception.Message)
        return $false
    }
    $lastError = ''
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            if (Test-DirectoryPathExists $Destination) {
                throw 'destination is a folder'
            }
            $timestampOk = [RetroArchiveNative]::CopyFileDataOnly($Source, $Destination, $ticks, $setTimestamp)
            if ($setTimestamp -and -not $timestampOk) {
                $script:TimestampWarnings++
            }
            return $true
        } catch {
            $lastError = $_.Exception.Message
            if ($attempt -lt 3) {
                Start-Sleep -Milliseconds 250
            }
        }
    }
    Write-Warning ("Cannot copy " + (Format-PathForDisplay $Source) + " -> " +
        (Format-PathForDisplay $Destination) + " after 3 attempts: " + $lastError)
    return $false
}

function Remove-FileRobust {
    param([string]$Path)
    Initialize-NativeHelpers
    try {
        if (Test-DirectoryPathExists $Path) {
            throw 'target path is a folder'
        }
        [RetroArchiveNative]::DeleteFileForce($Path) | Out-Null
        return $true
    } catch {
        Write-Warning ("Cannot remove file " + (Format-PathForDisplay $Path) +
            ": " + $_.Exception.Message)
        return $false
    }
}

function Remove-DirectoryRobust {
    param([string]$Path)
    Initialize-NativeHelpers
    try {
        [RetroArchiveNative]::DeleteDirectoryForce($Path) | Out-Null
        return $true
    } catch {
        Write-Warning ("Cannot remove folder " + (Format-PathForDisplay $Path) +
            ": " + $_.Exception.Message)
        return $false
    }
}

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
    $rootFull = $RootPath
    if ($rootFull.Length -gt 3) {
        $rootFull = $rootFull.TrimEnd('\')
    }
    $pathFull = $PathValue
    if ($pathFull.Length -gt 3) {
        $pathFull = $pathFull.TrimEnd('\')
    }
    $prefix = $rootFull.TrimEnd('\') + '\'
    if (-not $pathFull.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Path is outside the source root: $PathValue"
    }
    return $pathFull.Substring($prefix.Length)
}

function Test-MetaNoUsbTrue {
    param([string]$MetaPath)
    try {
        $extendedMetaPath = Get-ExtendedPath $MetaPath
        foreach ($line in [System.IO.File]::ReadAllLines($extendedMetaPath)) {
            $trimmed = $line.TrimEnd()
            if ($trimmed -match '^no_usb:\s*true\s*(#.*)?$') {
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
    $pending = New-Object System.Collections.Generic.Stack[object]
    $pending.Push([pscustomobject]@{ FullName = $RootPath; RelativePath = '' })
    while ($pending.Count -gt 0) {
        $currentItem = $pending.Pop()
        $currentInfo = New-Object System.IO.DirectoryInfo((Get-ExtendedPath $currentItem.FullName))
        $children = @()
        try {
            $children = @($currentInfo.EnumerateDirectories())
        } catch {
            $script:ScanWarnings++
            Write-Warning ("Cannot scan directory " + (Format-PathForDisplay $currentItem.FullName) +
                ": " + $_.Exception.Message)
            continue
        }
        foreach ($childInfo in ($children | Sort-Object -Property Name)) {
            if (Test-IgnoredName $childInfo.Name) {
                continue
            }
            if (Test-IsReparsePoint $childInfo) {
                continue
            }
            $relative = if ([string]::IsNullOrEmpty($currentItem.RelativePath)) {
                $childInfo.Name
            } else {
                $currentItem.RelativePath + '\' + $childInfo.Name
            }
            $childFull = Join-PathValue -BasePath $currentItem.FullName -ChildPath $childInfo.Name
            $metaPath = Join-PathValue -BasePath $childFull -ChildPath 'meta.yaml'
            $metaItem = Get-FileInfoSafe -Path $metaPath
            if ($null -ne $metaItem) {
                if (-not (Test-IsReparsePoint $metaItem)) {
                    $results.Add([pscustomobject]@{
                        FullName = $childFull
                        RelativePath = $relative
                        Location = $Location
                        NoUsb = Test-MetaNoUsbTrue -MetaPath $metaPath
                    })
                    continue
                }
            }
            $pending.Push([pscustomobject]@{
                FullName = $childFull
                RelativePath = $relative
            })
        }
    }
    return $results.ToArray()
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

function Write-ScanProgress {
    param(
        [string]$Activity,
        [string]$Phase,
        [int]$Current,
        [int]$Total,
        [int64]$Files,
        [string]$EntryName = ''
    )
    $percent = 0
    if ($Total -gt 0) {
        $percent = [int][Math]::Floor(($Current * 100.0) / $Total)
        if ($percent -gt 100) {
            $percent = 100
        }
    }
    $status = "{0}: {1}/{2} entries ({3}%), {4} files" -f $Phase, $Current, $Total, $percent, $Files
    if (-not [string]::IsNullOrWhiteSpace($EntryName)) {
        $display = $EntryName
        if ($display.Length -gt 70) {
            $display = "..." + $display.Substring($display.Length - 67)
        }
        $status += " - " + $display
    }
    Write-Progress -Activity $Activity -Status $status -PercentComplete $percent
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

function Get-DirectoryMap {
    param(
        [string]$RootPath,
        [bool]$ExcludeEaDir = $true,
        [string]$Activity = '',
        [string]$Phase = '',
        [int]$EntryIndex = 0,
        [int]$EntryTotal = 0,
        [int64]$BaseFiles = 0,
        [string]$EntryName = ''
    )
    $files = @{}
    $directories = @{}
    $fileCount = 0
    if (-not (Test-DirectoryPathExists $RootPath)) {
        return [pscustomobject]@{ Files = $files; Directories = $directories; FileCount = 0 }
    }
    $pending = New-Object System.Collections.Generic.Stack[object]
    $pending.Push([pscustomobject]@{ FullName = $RootPath; RelativePath = '' })
    while ($pending.Count -gt 0) {
        $currentItem = $pending.Pop()
        $currentInfo = New-Object System.IO.DirectoryInfo((Get-ExtendedPath $currentItem.FullName))
        try {
            foreach ($fileInfo in $currentInfo.EnumerateFiles()) {
                $relative = if ([string]::IsNullOrEmpty($currentItem.RelativePath)) {
                    $fileInfo.Name
                } else {
                    $currentItem.RelativePath + '\' + $fileInfo.Name
                }
                try {
                    if (Test-IsReparsePoint $fileInfo) {
                        continue
                    }
                    $fileFull = Join-PathValue -BasePath $currentItem.FullName -ChildPath $fileInfo.Name
                    $files[$relative.ToLowerInvariant()] = [pscustomobject]@{
                        FullName = $fileFull
                        RelativePath = $relative
                        Length = $fileInfo.Length
                        LastWriteTimeUtc = $fileInfo.LastWriteTimeUtc
                    }
                    $fileCount++
                    if ($Activity -ne '' -and ($fileCount % 250) -eq 0) {
                        Write-ScanProgress -Activity $Activity -Phase $Phase -Current $EntryIndex `
                            -Total $EntryTotal -Files ($BaseFiles + $fileCount) -EntryName $EntryName
                    }
                } catch {
                    $script:ScanWarnings++
                    Write-Warning ("Cannot inspect file " + (Format-PathForDisplay $relative) +
                        ": " + $_.Exception.Message)
                }
            }
        } catch {
            $script:ScanWarnings++
            Write-Warning ("Cannot scan directory " + (Format-PathForDisplay $currentItem.RelativePath) +
                ": " + $_.Exception.Message)
        }
        try {
            foreach ($dirInfo in $currentInfo.EnumerateDirectories()) {
                if (Test-IsReparsePoint $dirInfo) {
                    continue
                }
                if ($ExcludeEaDir -and $dirInfo.Name -eq '@eaDir') {
                    continue
                }
                $relative = if ([string]::IsNullOrEmpty($currentItem.RelativePath)) {
                    $dirInfo.Name
                } else {
                    $currentItem.RelativePath + '\' + $dirInfo.Name
                }
                $dirFull = Join-PathValue -BasePath $currentItem.FullName -ChildPath $dirInfo.Name
                $directories[$relative.ToLowerInvariant()] = [pscustomobject]@{
                    FullName = $dirFull
                    RelativePath = $relative
                    Depth = ($relative -split '\\').Count
                }
                $pending.Push([pscustomobject]@{
                    FullName = $dirFull
                    RelativePath = $relative
                })
            }
        } catch {
            $script:ScanWarnings++
            Write-Warning ("Cannot scan directory " + (Format-PathForDisplay $currentItem.RelativePath) +
                ": " + $_.Exception.Message)
            continue
        }
    }
    return [pscustomobject]@{
        Files = $files
        Directories = $directories
        FileCount = $fileCount
    }
}

function Get-EntryScans {
    param(
        [object[]]$Entries,
        [string]$Phase,
        [string]$Activity = 'Analyzing USB mirror'
    )
    $result = @{}
    $list = @($Entries)
    $total = $list.Count
    $fileCount = [int64]0
    $index = 0
    Write-Host ("Scanning {0} ({1} entries)..." -f $Phase, $total)
    Write-ScanProgress -Activity $Activity -Phase $Phase -Current 0 -Total $total -Files 0
    foreach ($entry in $list) {
        $index++
        $map = Get-DirectoryMap -RootPath $entry.FullName -Activity $Activity -Phase $Phase `
            -EntryIndex $index -EntryTotal $total -BaseFiles $fileCount -EntryName $entry.RelativePath
        $result[$entry.RelativePath.ToLowerInvariant()] = [pscustomobject]@{
            Entry = $entry
            Files = $map.Files
            Directories = $map.Directories
        }
        $fileCount += $map.FileCount
        Write-ScanProgress -Activity $Activity -Phase $Phase -Current $index -Total $total `
            -Files $fileCount -EntryName $entry.RelativePath
    }
    Write-Progress -Activity $Activity -Completed
    Write-Host ("Scanned {0}: {1} entries, {2} files" -f $Phase, $total, $fileCount)
    return $result
}

function Test-RootMetadataDir {
    param([string]$Name)
    return ($Name -eq '_logos' -or $Name -eq '_tools')
}

function Test-MetadataMirrorPath {
    param([string]$RelativePath)
    $lower = $RelativePath.ToLowerInvariant()
    return (
        $lower -eq '_logos' -or
        $lower.StartsWith('_logos\') -or
        $lower -eq '_tools' -or
        $lower.StartsWith('_tools\')
    )
}

function Get-LooseTree {
    param(
        [string]$RootPath,
        [string]$Location = 'local',
        [string]$Activity = '',
        [string]$Phase = '',
        [bool]$IncludeRootMetadata = $false
    )
    $files = New-Object System.Collections.Generic.List[object]
    $directories = New-Object System.Collections.Generic.List[object]
    if (-not (Test-DirectoryPathExists $RootPath)) {
        return [pscustomobject]@{ Files = @(); Directories = @() }
    }
    $pending = New-Object System.Collections.Generic.Stack[object]
    $pending.Push([pscustomobject]@{ FullName = $RootPath; RelativePath = '' })
    $fileCount = 0
    $dirCount = 0
    while ($pending.Count -gt 0) {
        $currentItem = $pending.Pop()
        $currentInfo = New-Object System.IO.DirectoryInfo((Get-ExtendedPath $currentItem.FullName))
        try {
            foreach ($fileInfo in $currentInfo.EnumerateFiles()) {
                if (Test-IgnoredName $fileInfo.Name) {
                    continue
                }
                $relative = if ([string]::IsNullOrEmpty($currentItem.RelativePath)) {
                    $fileInfo.Name
                } else {
                    $currentItem.RelativePath + '\' + $fileInfo.Name
                }
                try {
                    if (Test-IsReparsePoint $fileInfo) {
                        continue
                    }
                    $fileFull = Join-PathValue -BasePath $currentItem.FullName -ChildPath $fileInfo.Name
                    $files.Add([pscustomobject]@{
                        FullName = $fileFull
                        RelativePath = $relative
                        Depth = ($relative -split '\\').Count
                        Location = $Location
                        Length = $fileInfo.Length
                        LastWriteTimeUtc = $fileInfo.LastWriteTimeUtc
                    })
                    $fileCount++
                    if ($Activity -ne '' -and ($fileCount % 100) -eq 0) {
                        $status = "{0}: {1} files, {2} folders" -f $Phase, $fileCount, $dirCount
                        Write-Progress -Activity $Activity -Status $status
                    }
                } catch {
                    $script:ScanWarnings++
                    Write-Warning ("Cannot inspect loose file " + (Format-PathForDisplay $relative) +
                        ": " + $_.Exception.Message)
                }
            }
        } catch {
            $script:ScanWarnings++
            Write-Warning ("Cannot scan directory " + (Format-PathForDisplay $currentItem.RelativePath) +
                ": " + $_.Exception.Message)
        }
        try {
            $atRoot = [string]::IsNullOrEmpty($currentItem.RelativePath)
            foreach ($dirInfo in $currentInfo.EnumerateDirectories()) {
                $allowMetadataDir = $IncludeRootMetadata -and $atRoot -and (Test-RootMetadataDir $dirInfo.Name)
                if (-not $allowMetadataDir -and (Test-IgnoredName $dirInfo.Name)) {
                    continue
                }
                if (Test-IsReparsePoint $dirInfo) {
                    continue
                }
                $dirFull = Join-PathValue -BasePath $currentItem.FullName -ChildPath $dirInfo.Name
                $metaPath = Join-PathValue -BasePath $dirFull -ChildPath 'meta.yaml'
                $metaItem = Get-FileInfoSafe -Path $metaPath
                if ($null -ne $metaItem -and -not (Test-IsReparsePoint $metaItem)) {
                    continue
                }
                $relative = if ([string]::IsNullOrEmpty($currentItem.RelativePath)) {
                    $dirInfo.Name
                } else {
                    $currentItem.RelativePath + '\' + $dirInfo.Name
                }
                $directories.Add([pscustomobject]@{
                    FullName = $dirFull
                    RelativePath = $relative
                    Depth = ($relative -split '\\').Count
                    Location = $Location
                })
                $dirCount++
                if ($Activity -ne '' -and ($dirCount % 100) -eq 0) {
                    $status = "{0}: {1} files, {2} folders" -f $Phase, $fileCount, $dirCount
                    Write-Progress -Activity $Activity -Status $status
                }
                $pending.Push([pscustomobject]@{
                    FullName = $dirFull
                    RelativePath = $relative
                })
            }
        } catch {
            $script:ScanWarnings++
            Write-Warning ("Cannot scan directory " + (Format-PathForDisplay $currentItem.RelativePath) +
                ": " + $_.Exception.Message)
            continue
        }
    }
    if ($Activity -ne '') {
        $status = "{0}: {1} files, {2} folders" -f $Phase, $fileCount, $dirCount
        Write-Progress -Activity $Activity -Status $status
    }
    return [pscustomobject]@{
        Files = @($files.ToArray())
        Directories = @($directories.ToArray())
    }
}

function New-LooseMirrorPlan {
    param(
        [object[]]$Roots,
        [string]$TargetRootValue,
        [bool]$IncludeDeletions,
        [string]$Activity = 'Analyzing USB mirror'
    )
    $sourceFiles = @{}
    $sourceDirs = @{}
    $directoryList = New-Object System.Collections.Generic.List[object]
    foreach ($root in $Roots) {
        $loosePhase = "Loose files (" + $root.Location + ")"
        Write-Host ("Scanning loose files (" + $root.Location + ")...")
        $tree = Get-LooseTree -RootPath $root.Path -Location $root.Location `
            -Activity $Activity -Phase $loosePhase -IncludeRootMetadata $true
        Write-Host ("  " + @($tree.Files).Count + " files, " + @($tree.Directories).Count + " folders")
        foreach ($dir in @($tree.Directories)) {
            $key = $dir.RelativePath.ToLowerInvariant()
            if ($sourceFiles.ContainsKey($key)) {
                throw ("Path is a folder in one location and a file in another: " + $dir.RelativePath)
            }
            if (-not $sourceDirs.ContainsKey($key)) {
                $sourceDirs[$key] = $dir
                $directoryList.Add($dir)
            }
        }
        foreach ($file in @($tree.Files)) {
            $key = $file.RelativePath.ToLowerInvariant()
            if ($sourceDirs.ContainsKey($key)) {
                throw ("Path is a file in one location and a folder in another: " + $file.RelativePath)
            }
            if ($sourceFiles.ContainsKey($key)) {
                if (Test-MetadataMirrorPath $file.RelativePath) {
                    if ($root.Location -ne 'cloud') {
                        continue
                    }
                } else {
                    throw ("Loose file exists in both Local and Cloud: " + $file.RelativePath)
                }
            }
            $sourceFiles[$key] = [pscustomobject]@{
                FullName = $file.FullName
                RelativePath = $file.RelativePath
                Location = $root.Location
                Length = $file.Length
                LastWriteTimeUtc = $file.LastWriteTimeUtc
            }
        }
    }
    Write-Host 'Scanning loose files (target)...'
    $targetTree = Get-LooseTree -RootPath $TargetRootValue -Location 'target' `
        -Activity $Activity -Phase 'Loose files (target)' -IncludeRootMetadata $true
    Write-Host ("  " + @($targetTree.Files).Count + " files, " + @($targetTree.Directories).Count + " folders")
    $targetFiles = @{}
    foreach ($file in @($targetTree.Files)) {
        $targetFiles[$file.RelativePath.ToLowerInvariant()] = $file
    }
    $targetDirs = @{}
    foreach ($dir in @($targetTree.Directories)) {
        $targetDirs[$dir.RelativePath.ToLowerInvariant()] = $dir
    }
    $copyFiles = New-Object System.Collections.Generic.List[object]
    foreach ($key in @($sourceFiles.Keys | Sort-Object)) {
        $file = $sourceFiles[$key]
        $needsCopy = $true
        $sourceTimestamp = Get-MirrorTimestamp ([datetime]$file.LastWriteTimeUtc)
        if ($targetFiles.ContainsKey($key)) {
            $targetFile = $targetFiles[$key]
            $delta = $sourceTimestamp - $targetFile.LastWriteTimeUtc
            if ($file.Length -eq $targetFile.Length -and
                [Math]::Abs($delta.TotalSeconds) -le 2) {
                $needsCopy = $false
            }
        }
        if ($needsCopy) {
            $copyFiles.Add([pscustomobject]@{
                FullName = $file.FullName
                RelativePath = $file.RelativePath
                Location = $file.Location
                Length = $file.Length
                LastWriteTimeUtc = $sourceTimestamp
                Destination = Join-PathValue -BasePath $TargetRootValue -ChildPath $file.RelativePath
            })
        }
    }
    $staleFiles = New-Object System.Collections.Generic.List[object]
    $staleDirs = New-Object System.Collections.Generic.List[object]
    if ($IncludeDeletions) {
        foreach ($key in @($targetFiles.Keys | Sort-Object)) {
            if (-not $sourceFiles.ContainsKey($key)) {
                $staleFiles.Add($targetFiles[$key])
            }
        }
        foreach ($key in @($targetDirs.Keys | Sort-Object)) {
            if (-not $sourceDirs.ContainsKey($key)) {
                $staleDirs.Add($targetDirs[$key])
            }
        }
    }
    Write-Progress -Activity $Activity -Completed
    return [pscustomobject]@{
        Directories = @($directoryList.ToArray())
        CopyFiles = @($copyFiles.ToArray())
        StaleFiles = @($staleFiles.ToArray())
        StaleDirs = @($staleDirs.ToArray())
    }
}

function Invoke-LooseDeletePlan {
    param([object]$Plan, [string]$TargetRootValue)
    if ($null -eq $Plan) {
        return $true
    }
    $failed = $false
    foreach ($file in @($Plan.StaleFiles)) {
        if (Remove-FileRobust -Path $file.FullName) {
            Write-Host ("Removed stale loose file: " + (Format-PathForDisplay $file.RelativePath))
        } else {
            $failed = $true
        }
    }
    foreach ($dir in @($Plan.StaleDirs | Sort-Object -Property Depth -Descending)) {
        try {
            $dirExtended = Get-ExtendedPath $dir.FullName
            if ([System.IO.Directory]::Exists($dirExtended)) {
                $remaining = @([System.IO.Directory]::GetFileSystemEntries($dirExtended))
                if ($remaining.Count -eq 0) {
                    [System.IO.Directory]::Delete($dirExtended, $false)
                    Write-Host ("Removed empty stale loose folder: " + $dir.RelativePath)
                } else {
                    Write-Warning ("Stale loose folder not empty, keeping: " + $dir.RelativePath)
                }
            }
        } catch {
            Write-Warning ("Cannot remove stale loose folder " + $dir.RelativePath + ": " + $_.Exception.Message)
            $failed = $true
        }
    }
    return (-not $failed)
}

function Invoke-EntryDeletePlan {
    param(
        [string[]]$Files,
        [object[]]$Directories
    )
    $failed = $false
    foreach ($filePath in @($Files)) {
        if (-not (Remove-FileRobust -Path $filePath)) {
            $failed = $true
        }
    }
    foreach ($dir in @($Directories | Sort-Object -Property Depth -Descending)) {
        try {
            $dirExtended = Get-ExtendedPath $dir.FullName
            if ([System.IO.Directory]::Exists($dirExtended)) {
                $remaining = @([System.IO.Directory]::GetFileSystemEntries($dirExtended))
                if ($remaining.Count -eq 0) {
                    [System.IO.Directory]::Delete($dirExtended, $false)
                }
            }
        } catch {
            Write-Warning ("Cannot remove empty folder " + $dir.FullName + ": " + $_.Exception.Message)
            $failed = $true
        }
    }
    return (-not $failed)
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

function Remove-StaleTargetEntries {
    param([string]$TargetRootValue, [object[]]$StaleEntries)
    foreach ($entry in @($StaleEntries)) {
        $relative = Get-RelativePath -RootPath $TargetRootValue -PathValue $entry.FullName
        if ([string]::IsNullOrWhiteSpace($relative)) {
            continue
        }
        $item = $null
        try {
            $item = New-Object System.IO.DirectoryInfo((Get-ExtendedPath $entry.FullName))
            if (-not $item.Exists) {
                $item = $null
            }
        } catch {
            $item = $null
        }
        if ($null -eq $item) {
            continue
        }
        if (Test-IsReparsePoint $item) {
            Write-Warning "Skipping reparse point while removing stale entry: $($entry.RelativePath)"
            continue
        }
        Write-Host ("Removing stale target entry: " + (Format-PathForDisplay $relative))
        if (-not (Remove-DirectoryRobust -Path $entry.FullName)) {
            throw "Cannot remove stale target entry: $relative"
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

$loosePlan = $null
$activity = 'Analyzing USB mirror'

$localSourceEntries = @($includedEntries | Where-Object { $_.Location -eq 'local' })
$cloudSourceEntries = @($includedEntries | Where-Object { $_.Location -eq 'cloud' })

$modeLabel = if ($mirrorMode) { 'mirror (copy/update + delete)' } else { 'copy/update only' }
Write-Host ("Analyzing overlay: $Overlay; mode: $modeLabel")

$sourceScans = @{}
$localScans = Get-EntryScans -Entries $localSourceEntries -Phase 'Local entries' -Activity $activity
$cloudScans = Get-EntryScans -Entries $cloudSourceEntries -Phase 'Cloud entries' -Activity $activity
foreach ($scanSet in @($localScans, $cloudScans)) {
    foreach ($key in $scanSet.Keys) {
        $sourceScans[$key] = $scanSet[$key]
    }
}

$targetEntries = @()
if (Test-DirectoryPathExists $TargetRoot) {
    $targetEntries = @(Get-ArchiveEntries -RootPath $TargetRoot -Location 'target')
}
$targetScans = Get-EntryScans -Entries $targetEntries -Phase 'Target entries' -Activity $activity

$excludedEntryKeys = @{}
foreach ($entry in @($excludedEntries)) {
    $excludedEntryKeys[$entry.RelativePath.ToLowerInvariant()] = $true
}

$copyRows = New-Object System.Collections.Generic.List[object]
$copyFileOps = New-Object System.Collections.Generic.List[object]
$copyDirOps = New-Object System.Collections.Generic.List[object]
$deleteRows = New-Object System.Collections.Generic.List[object]
$entryDeleteFiles = New-Object System.Collections.Generic.List[string]
$entryDeleteDirs = New-Object System.Collections.Generic.List[object]
$staleTargetEntries = New-Object System.Collections.Generic.List[object]

foreach ($key in @($sourceScans.Keys | Sort-Object)) {
    $scan = $sourceScans[$key]
    $entry = $scan.Entry
    $sourceFiles = $scan.Files
    $sourceDirs = $scan.Directories
    $targetExists = $targetScans.ContainsKey($key)
    if ($targetExists) {
        $targetScan = $targetScans[$key]
        $targetFiles = $targetScan.Files
        $targetDirs = $targetScan.Directories
    } else {
        $targetFiles = @{}
        $targetDirs = @{}
    }
    $copyFileCount = 0
    $copyBytes = [int64]0
    $newCount = 0
    $updateCount = 0
    $entryCopyDest = Join-Path $TargetRoot $entry.RelativePath
    $entryCopyFileOps = New-Object System.Collections.Generic.List[object]
    foreach ($fileKey in @($sourceFiles.Keys | Sort-Object)) {
        $sourceFile = $sourceFiles[$fileKey]
        $needsCopy = $true
        $sourceTimestamp = Get-MirrorTimestamp ([datetime]$sourceFile.LastWriteTimeUtc)
        if ($targetFiles.ContainsKey($fileKey)) {
            $targetFile = $targetFiles[$fileKey]
            $delta = $sourceTimestamp - $targetFile.LastWriteTimeUtc
            if ($sourceFile.Length -eq $targetFile.Length -and
                [Math]::Abs($delta.TotalSeconds) -le 2) {
                $needsCopy = $false
            } else {
                $updateCount++
            }
        } else {
            $newCount++
        }
        if ($needsCopy) {
            $copyFileCount++
            $copyBytes += $sourceFile.Length
            $entryCopyFileOps.Add([pscustomobject]@{
                Source = $sourceFile.FullName
                Destination = Join-PathValue -BasePath $entryCopyDest -ChildPath $sourceFile.RelativePath
                RelativePath = $entry.RelativePath + '\' + $sourceFile.RelativePath
                Length = $sourceFile.Length
                LastWriteTimeUtc = $sourceTimestamp
            })
        }
    }
    $newDirectory = $false
    foreach ($dirKey in @($sourceDirs.Keys)) {
        if (-not $targetDirs.ContainsKey($dirKey)) {
            $newDirectory = $true
            break
        }
    }
    if ((-not $targetExists) -or $copyFileCount -gt 0 -or $newDirectory) {
        $copyRows.Add([pscustomobject]@{
            RelativePath = $entry.RelativePath
            Location = $entry.Location
            FileCount = $copyFileCount
            Bytes = $copyBytes
            NewCount = $newCount
            UpdateCount = $updateCount
        })
        foreach ($op in $entryCopyFileOps) {
            $copyFileOps.Add($op)
        }
        foreach ($dirKey in @($sourceDirs.Keys | Sort-Object)) {
            if (-not $targetDirs.ContainsKey($dirKey)) {
                $dirInfo = $sourceDirs[$dirKey]
                $copyDirOps.Add([pscustomobject]@{
                    Destination = Join-PathValue -BasePath $entryCopyDest -ChildPath $dirInfo.RelativePath
                    Depth = $dirInfo.Depth
                })
            }
        }
    }
    if ($mirrorMode -and $targetExists) {
        $deleteFileCount = 0
        $deleteFileBytes = [int64]0
        foreach ($fileKey in @($targetFiles.Keys | Sort-Object)) {
            if (-not $sourceFiles.ContainsKey($fileKey)) {
                $targetFile = $targetFiles[$fileKey]
                $deleteFileCount++
                $deleteFileBytes += $targetFile.Length
                $entryDeleteFiles.Add($targetFile.FullName)
            }
        }
        $deleteDirCount = 0
        foreach ($dirKey in @($targetDirs.Keys | Sort-Object)) {
            if (-not $sourceDirs.ContainsKey($dirKey)) {
                $entryDeleteDirs.Add($targetDirs[$dirKey])
                $deleteDirCount++
            }
        }
        if ($deleteFileCount -gt 0 -or $deleteDirCount -gt 0) {
            $deleteRows.Add([pscustomobject]@{
                RelativePath = $entry.RelativePath
                Reason = 'extra files in target'
                FileCount = $deleteFileCount
                Bytes = $deleteFileBytes
            })
        }
    }
}

foreach ($key in @($targetScans.Keys | Sort-Object)) {
    if ($sourceScans.ContainsKey($key)) {
        continue
    }
    $scan = $targetScans[$key]
    $entry = $scan.Entry
    $files = $scan.Files
    $bytes = [int64]0
    foreach ($file in $files.Values) {
        $bytes += $file.Length
    }
    $reason = if ($excludedEntryKeys.ContainsKey($key)) { 'no_usb excluded' } else { 'not in selected sources' }
    if ($mirrorMode) {
        $deleteRows.Add([pscustomobject]@{
            RelativePath = $entry.RelativePath
            Reason = $reason
            FileCount = $files.Count
            Bytes = $bytes
        })
        $staleTargetEntries.Add($entry)
    }
}

if (-not $UsbOnly) {
    $looseRoots = @()
    if ($includeLocal) {
        $looseRoots += [pscustomobject]@{ Path = $Source; Location = 'local' }
    }
    if ($includeCloud) {
        $looseRoots += [pscustomobject]@{ Path = $CloudSource; Location = 'cloud' }
    }
    $loosePlan = New-LooseMirrorPlan -Roots $looseRoots -TargetRootValue $TargetRoot `
        -IncludeDeletions $mirrorMode -Activity $activity
    foreach ($locationName in @('local', 'cloud')) {
        $files = @($loosePlan.CopyFiles | Where-Object { $_.Location -eq $locationName })
        if ($files.Count -gt 0) {
            $bytes = [int64]0
            foreach ($file in $files) {
                $bytes += [int64]$file.Length
            }
            $copyRows.Add([pscustomobject]@{
                RelativePath = '(loose files)'
                Location = $locationName
                FileCount = $files.Count
                Bytes = $bytes
                NewCount = $files.Count
                UpdateCount = 0
            })
        }
    }
    foreach ($file in @($loosePlan.CopyFiles)) {
        $copyFileOps.Add([pscustomobject]@{
            Source = $file.FullName
            Destination = $file.Destination
            RelativePath = '(loose files)\' + $file.RelativePath
            Length = $file.Length
            LastWriteTimeUtc = $file.LastWriteTimeUtc
        })
    }
    foreach ($dir in @($loosePlan.Directories)) {
        $copyDirOps.Add([pscustomobject]@{
            Destination = Join-PathValue -BasePath $TargetRoot -ChildPath $dir.RelativePath
            Depth = $dir.Depth
        })
    }
    if ($mirrorMode) {
        $staleLooseFiles = @($loosePlan.StaleFiles)
        $staleLooseDirs = @($loosePlan.StaleDirs)
        if ($staleLooseFiles.Count -gt 0 -or $staleLooseDirs.Count -gt 0) {
            $bytes = [int64]0
            foreach ($file in $staleLooseFiles) {
                $bytes += [int64]$file.Length
            }
            $deleteRows.Add([pscustomobject]@{
                RelativePath = '(loose files)'
                Reason = 'stale loose files'
                FileCount = $staleLooseFiles.Count
                Bytes = $bytes
            })
        }
    }
}

$copyLocalRows = @($copyRows | Where-Object { $_.Location -eq 'local' } | Sort-Object -Property RelativePath)
$copyCloudRows = @($copyRows | Where-Object { $_.Location -eq 'cloud' } | Sort-Object -Property RelativePath)
$deleteRowsSorted = @($deleteRows | Sort-Object -Property RelativePath)
$copyLocalFiles = 0
$copyLocalBytes = [int64]0
foreach ($row in $copyLocalRows) {
    $copyLocalFiles += [int]$row.FileCount
    $copyLocalBytes += [int64]$row.Bytes
}
$copyCloudFiles = 0
$copyCloudBytes = [int64]0
foreach ($row in $copyCloudRows) {
    $copyCloudFiles += [int]$row.FileCount
    $copyCloudBytes += [int64]$row.Bytes
}
$totalCopyFiles = $copyLocalFiles + $copyCloudFiles
$totalCopyBytes = $copyLocalBytes + $copyCloudBytes
$totalDeleteFiles = 0
$totalDeleteBytes = [int64]0
foreach ($row in $deleteRowsSorted) {
    $totalDeleteFiles += [int]$row.FileCount
    $totalDeleteBytes += [int64]$row.Bytes
}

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
if ($excludedEntries.Count -gt 0 -and -not $IncludeNoUsb) {
    Write-Host ("Skipped by no_usb: {0} entries (use -IncludeNoUsb to include)" -f $excludedEntries.Count)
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
if ($script:ScanWarnings -gt 0) {
    Write-Host ("Scan warnings: {0}" -f $script:ScanWarnings)
}

$nothingToDo = ($copyRows.Count -eq 0 -and $deleteRowsSorted.Count -eq 0)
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
                "Apply {0} copy entries ({1}) and {2} delete entries ({3})? (y/N)" -f $copyRows.Count, $totalCopyFiles, $deleteRowsSorted.Count, $totalDeleteFiles
            } else {
                "Apply {0} copy entries ({1})? (y/N)" -f $copyRows.Count, $totalCopyFiles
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
$currentStep = 'delete stale target entries'
try {
    if ($mirrorMode) {
        if ($staleTargetEntries.Count -gt 0) {
            Write-Host ("Deleting stale target entries ({0})..." -f $staleTargetEntries.Count)
            Remove-StaleTargetEntries -TargetRootValue $TargetRoot -StaleEntries $staleTargetEntries.ToArray()
        }
        $currentStep = 'delete extra entry files'
        if ($entryDeleteFiles.Count -gt 0 -or $entryDeleteDirs.Count -gt 0) {
            Write-Host ("Deleting extra entry files/folders ({0} files, {1} folders)..." -f $entryDeleteFiles.Count, $entryDeleteDirs.Count)
            if (-not (Invoke-EntryDeletePlan -Files $entryDeleteFiles.ToArray() -Directories $entryDeleteDirs.ToArray())) {
                Write-Host 'Mirror finished with delete errors.'
                exit 1
            }
        }
        $currentStep = 'delete stale loose files'
        if ($null -ne $loosePlan) {
            $staleLooseCount = @($loosePlan.StaleFiles).Count + @($loosePlan.StaleDirs).Count
            if ($staleLooseCount -gt 0) {
                Write-Host ("Deleting stale loose files/folders ({0})..." -f $staleLooseCount)
                if (-not (Invoke-LooseDeletePlan -Plan $loosePlan -TargetRootValue $TargetRoot)) {
                    Write-Host 'Mirror finished with delete errors.'
                    exit 1
                }
            }
        }
    }

    $currentStep = 'copy files'
    $folderFailures = 0
    $copyFailed = 0
    if ($copyDirOps.Count -gt 0) {
        foreach ($dir in @($copyDirOps | Sort-Object -Property Depth)) {
            try {
                $dirExtended = Get-ExtendedPath $dir.Destination
                if (-not [System.IO.Directory]::Exists($dirExtended)) {
                    [System.IO.Directory]::CreateDirectory($dirExtended) | Out-Null
                }
            } catch {
                $folderFailures++
                Write-Warning ("Cannot create folder " + (Format-PathForDisplay $dir.Destination) +
                    ": " + $_.Exception.Message)
            }
        }
    }
    if ($copyFileOps.Count -gt 0) {
        Write-Host ("Copying files ({0} files, {1})..." -f $copyFileOps.Count, (Format-Bytes $totalCopyBytes))
        $copyIndex = 0
        $copiedBytes = [int64]0
        foreach ($file in $copyFileOps) {
            $copyIndex++
            if (Copy-FileDataOnly -Source $file.Source -Destination $file.Destination -LastWriteTimeUtc $file.LastWriteTimeUtc) {
                $copiedBytes += [int64]$file.Length
            } else {
                $copyFailed++
            }
            if (($copyIndex % 25) -eq 0 -or $copyIndex -eq $copyFileOps.Count) {
                $percent = [int][Math]::Floor(($copyIndex * 100.0) / $copyFileOps.Count)
                if ($percent -gt 100) {
                    $percent = 100
                }
                $status = "Copying files: {0}/{1} ({2}%), {3}" -f $copyIndex, $copyFileOps.Count, $percent, (Format-Bytes ([int64]$copiedBytes))
                Write-Progress -Activity 'USB mirror apply' -Status $status -PercentComplete $percent
            }
        }
        Write-Progress -Activity 'USB mirror apply' -Completed
        if ($script:TimestampWarnings -gt 0) {
            Write-Host ("Timestamp warnings: {0} files copied without exact timestamp." -f $script:TimestampWarnings)
        }
    }
    if ($folderFailures -gt 0) {
        Write-Host ("Mirror finished with folder errors: {0} folders could not be created." -f $folderFailures)
    }
    if ($copyFailed -gt 0) {
        Write-Host ("Mirror finished with copy errors: {0} of {1} files failed." -f $copyFailed, $copyFileOps.Count)
    }
    if ($folderFailures -gt 0 -or $copyFailed -gt 0) {
        exit 1
    }
} catch {
    $line = $_.InvocationInfo.ScriptLineNumber
    Write-Host ("ERROR during mirror apply [" + $currentStep + "] at script line " + $line + ": " + $_.Exception.Message)
    exit 1
}
Write-Host 'Mirror finished successfully.'
exit 0
