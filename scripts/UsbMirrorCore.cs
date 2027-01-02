// Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
// Licensed under the MIT License. See LICENSE file in project root for details.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

public static class RetroArchiveNative
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool DeleteFileW(string lpFileName);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool RemoveDirectoryW(string lpPathName);
    [DllImport("mpr.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int WNetGetConnectionW(string lpLocalName, StringBuilder lpRemoteName, ref int lpnLength);

    private static readonly Dictionary<string, string> DriveUncCache =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    private static string GetMappedDriveUnc(string path)
    {
        if (path.Length < 2 || path[1] != ':' || !char.IsLetter(path[0]))
        {
            return null;
        }
        string drive = path.Substring(0, 2);
        string cached;
        lock (DriveUncCache)
        {
            if (!DriveUncCache.TryGetValue(drive, out cached))
            {
                StringBuilder buffer = new StringBuilder(1024);
                int length = buffer.Capacity;
                int result = WNetGetConnectionW(drive, buffer, ref length);
                cached = result == 0 ? buffer.ToString() : "";
                DriveUncCache[drive] = cached;
            }
        }
        return string.IsNullOrEmpty(cached) ? null : cached;
    }

    public static string ToExtendedPath(string path)
    {
        if (string.IsNullOrEmpty(path))
        {
            return path;
        }
        if (Path.DirectorySeparatorChar == '/')
        {
            return path;
        }
        if (path.StartsWith("\\\\?\\"))
        {
            return path;
        }
        if (path.StartsWith("\\\\"))
        {
            return "\\\\?\\UNC\\" + path.Substring(2);
        }
        string mapped = GetMappedDriveUnc(path);
        if (mapped != null)
        {
            string rest = path.Substring(2);
            if (rest.StartsWith("\\"))
            {
                rest = rest.Substring(1);
            }
            return "\\\\?\\UNC\\" + mapped.TrimStart('\\') + (rest.Length > 0 ? "\\" + rest : "");
        }
        return "\\\\?\\" + path;
    }

    private static void ClearBlockingAttributes(string extendedPath)
    {
        try
        {
            FileAttributes attrs = File.GetAttributes(extendedPath);
            FileAttributes blocking = FileAttributes.ReadOnly | FileAttributes.Hidden | FileAttributes.System;
            if ((attrs & blocking) != 0)
            {
                File.SetAttributes(extendedPath, attrs & ~blocking);
            }
        }
        catch
        {
        }
    }

    public static bool CopyFileDataOnly(string source, string destination, long lastWriteTicks, bool setTimestamp)
    {
        string sourcePath = ToExtendedPath(source);
        string destinationPath = ToExtendedPath(destination);
        if (File.Exists(destinationPath))
        {
            ClearBlockingAttributes(destinationPath);
        }
        using (var src = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read, 1048576, FileOptions.SequentialScan))
        using (var dst = new FileStream(destinationPath, FileMode.Create, FileAccess.Write, FileShare.None, 1048576, FileOptions.SequentialScan))
        {
            src.CopyTo(dst, 1048576);
        }
        if (setTimestamp)
        {
            DateTime target = new DateTime(lastWriteTicks, DateTimeKind.Utc);
            DateTime min = new DateTime(1980, 1, 2, 0, 0, 0, DateTimeKind.Utc);
            DateTime max = new DateTime(2107, 12, 30, 0, 0, 0, DateTimeKind.Utc);
            if (target < min)
            {
                target = min;
            }
            else if (target > max)
            {
                target = max;
            }
            try
            {
                File.SetLastWriteTimeUtc(destinationPath, target);
                return true;
            }
            catch
            {
                return false;
            }
        }
        return true;
    }

    public static bool DeleteFileForce(string path)
    {
        string extended = ToExtendedPath(path);
        if (!File.Exists(extended))
        {
            return true;
        }
        ClearBlockingAttributes(extended);
        if (DeleteFileW(extended))
        {
            return true;
        }
        int code = Marshal.GetLastWin32Error();
        if (code == 2 || code == 3)
        {
            return true;
        }
        throw new IOException("Win32 error " + code);
    }

    private static void DeleteDirectoryTree(string extendedPath)
    {
        string[] files = Directory.GetFiles(extendedPath);
        foreach (string file in files)
        {
            if (!DeleteFileW(file))
            {
                int code = Marshal.GetLastWin32Error();
                if (code != 2 && code != 3)
                {
                    ClearBlockingAttributes(file);
                    if (!DeleteFileW(file))
                    {
                        int retryCode = Marshal.GetLastWin32Error();
                        if (retryCode != 2 && retryCode != 3)
                        {
                            throw new IOException("Win32 error " + retryCode + " deleting " + file);
                        }
                    }
                }
            }
        }
        string[] directories = Directory.GetDirectories(extendedPath);
        foreach (string directory in directories)
        {
            DeleteDirectoryTree(directory);
            ClearBlockingAttributes(directory);
            if (!RemoveDirectoryW(directory))
            {
                int code = Marshal.GetLastWin32Error();
                if (code != 2 && code != 3)
                {
                    throw new IOException("Win32 error " + code + " removing " + directory);
                }
            }
        }
    }

    public static bool DeleteDirectoryForce(string path)
    {
        string extended = ToExtendedPath(path);
        if (!Directory.Exists(extended))
        {
            return true;
        }
        DeleteDirectoryTree(extended);
        ClearBlockingAttributes(extended);
        if (!RemoveDirectoryW(extended))
        {
            int code = Marshal.GetLastWin32Error();
            if (code != 2 && code != 3)
            {
                throw new IOException("Win32 error " + code);
            }
        }
        return true;
    }

    public static bool DeleteEmptyDirectory(string path)
    {
        string extended = ToExtendedPath(path);
        if (!Directory.Exists(extended))
        {
            return true;
        }
        ClearBlockingAttributes(extended);
        if (RemoveDirectoryW(extended))
        {
            return true;
        }
        int code = Marshal.GetLastWin32Error();
        if (code == 2 || code == 3)
        {
            return true;
        }
        throw new IOException("Win32 error " + code);
    }

    public static bool FileExists(string path)
    {
        return !string.IsNullOrEmpty(path) && File.Exists(ToExtendedPath(path));
    }

    public static bool DirectoryExists(string path)
    {
        return !string.IsNullOrEmpty(path) && Directory.Exists(ToExtendedPath(path));
    }

    public static void EnsureDirectory(string path)
    {
        Directory.CreateDirectory(ToExtendedPath(path));
    }

    public static string[] GetFileSystemEntries(string path)
    {
        return Directory.GetFileSystemEntries(ToExtendedPath(path));
    }
}

public class UsbMirrorEntryInfo
{
    public string FullPath { get; set; }
    public string RelativePath { get; set; }
    public string Location { get; set; }
    public bool NoUsb { get; set; }
}

public class UsbMirrorEntryRow
{
    public string RelativePath { get; set; }
    public string Location { get; set; }
    public int FileCount { get; set; }
    public long Bytes { get; set; }
    public int NewCount { get; set; }
    public int UpdateCount { get; set; }
    public string Reason { get; set; }
}

public class UsbMirrorOptions
{
    public string Source { get; set; }
    public string CloudSource { get; set; }
    public string TargetRoot { get; set; }
    public bool IncludeLocal { get; set; }
    public bool IncludeCloud { get; set; }
    public bool IncludeNoUsb { get; set; }
    public bool UsbOnly { get; set; }
    public bool MirrorMode { get; set; }
    public int ScanWorkers { get; set; }
    public UsbMirrorEntryInfo[] LocalEntries { get; set; }
    public UsbMirrorEntryInfo[] CloudEntries { get; set; }
}

public class UsbMirrorApplyResult
{
    public int FolderFailures { get; set; }
    public int CopyFailures { get; set; }
    public int DeleteFailures { get; set; }
    public int TimestampWarnings { get; set; }
    public int TotalCopyFiles { get; set; }
    public int CopiedFiles { get; set; }
    public long CopiedBytes { get; set; }
}

internal class FileRecord
{
    public string RelativePath;
    public long Length;
    public long LastWriteTicksUtc;
    public string Root;
    public string Location;
}

internal class DirRecord
{
    public string RelativePath;
    public int Depth;
    public string Location;
}

internal class ScanTreeResult
{
    public ConcurrentDictionary<string, FileRecord> Files =
        new ConcurrentDictionary<string, FileRecord>(StringComparer.OrdinalIgnoreCase);
    public ConcurrentDictionary<string, DirRecord> Dirs =
        new ConcurrentDictionary<string, DirRecord>(StringComparer.OrdinalIgnoreCase);
    public long FileCount;
    public long TotalBytes;
    public long Folders;
    public int Warnings;
}

internal class CopyFileOp
{
    public string SourceRoot;
    public string DestinationRoot;
    public string RelativePath;
    public long Length;
    public long LastWriteTicksUtc;
}

internal class CopyDirOp
{
    public string DestinationRoot;
    public string RelativePath;
    public int Depth;
}

internal class StaleEntryOp
{
    public string FullPath;
    public string RelativePath;
}

internal class DeleteFileOp
{
    public string Root;
    public string RelativePath;
    public bool LogDelete;
}

internal class DeleteDirOp
{
    public string Root;
    public string RelativePath;
    public int Depth;
    public bool LogEmpty;
}

internal class ProgressState
{
    public string Phase;
    public int CurrentEntry;
    public int TotalEntries;
    public long Files;
    public long Folders;
    public volatile string EntryName;
    public bool LooseMode;
}

internal class ProgressReporter
{
    private readonly object sync = new object();
    private DateTime lastProgress = DateTime.MinValue;
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly TimeSpan interval = TimeSpan.FromSeconds(1.0);

    public void WriteLine(string message)
    {
        lock (sync)
        {
            Console.WriteLine(message);
        }
    }

    public void Warning(string message)
    {
        lock (sync)
        {
            Console.WriteLine("WARNING: " + message);
        }
    }

    public void PhaseStart(string title)
    {
        lock (sync)
        {
            Console.WriteLine(title);
            lastProgress = DateTime.UtcNow;
        }
    }

    public void DiscoveryStart(string phase)
    {
        lock (sync)
        {
            Console.WriteLine("Discovering entries (" + phase + ")...");
            lastProgress = DateTime.UtcNow;
        }
    }

    public void ReportDiscovery(
        string phase,
        long directories,
        int entries,
        string currentPath,
        bool force)
    {
        lock (sync)
        {
            DateTime now = DateTime.UtcNow;
            if (!force && (now - lastProgress) < interval)
            {
                return;
            }
            lastProgress = now;
            string suffix = "";
            if (!string.IsNullOrEmpty(currentPath))
            {
                suffix = " - path: " + TruncatePath(currentPath);
            }
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Discovering entries ({0}): {1} dirs, {2} entries{3}",
                phase, directories, entries, suffix));
        }
    }

    public void DiscoveryComplete(string phase, long directories, int entries, TimeSpan elapsed)
    {
        lock (sync)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Discovered entries ({0}): {1} entries, {2} directories ({3:F1}s)",
                phase, entries, directories, elapsed.TotalSeconds));
        }
    }

    public void Report(ProgressState state, bool force)
    {
        lock (sync)
        {
            DateTime now = DateTime.UtcNow;
            if (!force && (now - lastProgress) < interval)
            {
                return;
            }
            lastProgress = now;
            long files = Interlocked.Read(ref state.Files);
            if (state.LooseMode)
            {
                long folders = Interlocked.Read(ref state.Folders);
                string suffix = "";
                string currentPath = state.EntryName;
                if (!string.IsNullOrEmpty(currentPath))
                {
                    suffix = " - path: " + TruncatePath(currentPath);
                }
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "{0}: {1} files, {2} folders{3}", state.Phase, files, folders, suffix));
                return;
            }
            int percent = 0;
            if (state.TotalEntries > 0)
            {
                percent = (int)Math.Floor((state.CurrentEntry * 100.0) / state.TotalEntries);
                if (percent > 100)
                {
                    percent = 100;
                }
            }
            string entrySuffix = "";
            string entryName = state.EntryName;
            if (!string.IsNullOrEmpty(entryName))
            {
                entrySuffix = " - entry: " + TruncatePath(entryName);
            }
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "{0}: {1}/{2} ({3}%), {4} files{5}",
                state.Phase, state.CurrentEntry, state.TotalEntries, percent, files, entrySuffix));
        }
    }

    public void PhaseComplete(string phase, int entries, long files, TimeSpan elapsed)
    {
        lock (sync)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Scanned {0}: {1} entries, {2} files ({3:F1}s)",
                phase, entries, files, elapsed.TotalSeconds));
        }
    }

    private static string TruncatePath(string value)
    {
        if (value.Length > 70)
        {
            return "..." + value.Substring(value.Length - 67);
        }
        return value;
    }
}

public class UsbMirrorPlan
{
    public List<UsbMirrorEntryRow> CopyLocalRows { get; set; }
    public List<UsbMirrorEntryRow> CopyCloudRows { get; set; }
    public List<UsbMirrorEntryRow> DeleteRows { get; set; }
    public int CopyLocalFiles { get; set; }
    public long CopyLocalBytes { get; set; }
    public int CopyCloudFiles { get; set; }
    public long CopyCloudBytes { get; set; }
    public int TotalCopyFiles { get; set; }
    public long TotalCopyBytes { get; set; }
    public int TotalDeleteFiles { get; set; }
    public long TotalDeleteBytes { get; set; }
    public int ExcludedCount { get; set; }
    public int ScanWarnings { get; set; }
    public double AnalysisSeconds { get; set; }

    internal bool MirrorMode;
    internal bool UsbOnly;
    internal string TargetRoot;
    internal List<CopyFileOp> CopyFiles = new List<CopyFileOp>();
    internal List<CopyDirOp> CopyDirs = new List<CopyDirOp>();
    internal List<StaleEntryOp> StaleEntries = new List<StaleEntryOp>();
    internal List<DeleteFileOp> EntryDeleteFiles = new List<DeleteFileOp>();
    internal List<DeleteDirOp> EntryDeleteDirs = new List<DeleteDirOp>();
    internal List<DeleteFileOp> LooseDeleteFiles = new List<DeleteFileOp>();
    internal List<DeleteDirOp> LooseDeleteDirs = new List<DeleteDirOp>();

    public UsbMirrorApplyResult Apply()
    {
        var result = new UsbMirrorApplyResult();
        result.TotalCopyFiles = CopyFiles.Count;
        var ensuredDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var failedDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        if (MirrorMode)
        {
            if (StaleEntries.Count > 0)
            {
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting stale target entries ({0})...", StaleEntries.Count));
                foreach (StaleEntryOp entry in StaleEntries)
                {
                    Console.WriteLine("Removing stale target entry: " + UsbMirrorCore.EscapePath(entry.RelativePath));
                    try
                    {
                        RetroArchiveNative.DeleteDirectoryForce(entry.FullPath);
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        Console.WriteLine("WARNING: Cannot remove stale target entry: " +
                            UsbMirrorCore.EscapePath(entry.RelativePath) + ": " + ex.Message);
                    }
                }
            }

            if (EntryDeleteFiles.Count > 0 || EntryDeleteDirs.Count > 0)
            {
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting extra entry files/folders ({0} files, {1} folders)...",
                    EntryDeleteFiles.Count, EntryDeleteDirs.Count));
                foreach (DeleteFileOp file in EntryDeleteFiles)
                {
                    string fullPath = UsbMirrorCore.JoinPath(file.Root, file.RelativePath);
                    try
                    {
                        RetroArchiveNative.DeleteFileForce(fullPath);
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        Console.WriteLine("WARNING: Cannot remove file " +
                            UsbMirrorCore.EscapePath(fullPath) + ": " + ex.Message);
                    }
                }
                foreach (DeleteDirOp dir in EntryDeleteDirs
                    .OrderByDescending(d => d.Depth)
                    .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
                {
                    string fullPath = UsbMirrorCore.JoinPath(dir.Root, dir.RelativePath);
                    try
                    {
                        if (RetroArchiveNative.DirectoryExists(fullPath))
                        {
                            string[] remaining = RetroArchiveNative.GetFileSystemEntries(fullPath);
                            if (remaining.Length == 0)
                            {
                                RetroArchiveNative.DeleteEmptyDirectory(fullPath);
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        Console.WriteLine("WARNING: Cannot remove empty folder " +
                            UsbMirrorCore.EscapePath(fullPath) + ": " + ex.Message);
                    }
                }
            }

            int staleLooseCount = LooseDeleteFiles.Count + LooseDeleteDirs.Count;
            if (staleLooseCount > 0)
            {
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting stale loose files/folders ({0})...", staleLooseCount));
                foreach (DeleteFileOp file in LooseDeleteFiles)
                {
                    string fullPath = UsbMirrorCore.JoinPath(file.Root, file.RelativePath);
                    try
                    {
                        RetroArchiveNative.DeleteFileForce(fullPath);
                        Console.WriteLine("Removed stale loose file: " +
                            UsbMirrorCore.EscapePath(file.RelativePath));
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        Console.WriteLine("WARNING: Cannot remove file " +
                            UsbMirrorCore.EscapePath(fullPath) + ": " + ex.Message);
                    }
                }
                foreach (DeleteDirOp dir in LooseDeleteDirs
                    .OrderByDescending(d => d.Depth)
                    .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
                {
                    string fullPath = UsbMirrorCore.JoinPath(dir.Root, dir.RelativePath);
                    try
                    {
                        if (!RetroArchiveNative.DirectoryExists(fullPath))
                        {
                            continue;
                        }
                        string[] remaining = RetroArchiveNative.GetFileSystemEntries(fullPath);
                        if (remaining.Length == 0)
                        {
                            RetroArchiveNative.DeleteEmptyDirectory(fullPath);
                            Console.WriteLine("Removed empty stale loose folder: " +
                                UsbMirrorCore.EscapePath(dir.RelativePath));
                        }
                        else
                        {
                            Console.WriteLine("WARNING: Stale loose folder not empty, keeping: " +
                                UsbMirrorCore.EscapePath(dir.RelativePath));
                        }
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        Console.WriteLine("WARNING: Cannot remove stale loose folder " +
                            UsbMirrorCore.EscapePath(dir.RelativePath) + ": " + ex.Message);
                    }
                }
            }
        }

        if (CopyFiles.Count > 0)
        {
            result.TotalCopyFiles = CopyFiles.Count;
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Copying files ({0} files, {1})...", CopyFiles.Count,
                UsbMirrorCore.FormatBytesValue(TotalCopyBytes)));
        }

        int copyIndex = 0;
        DateTime lastCopyProgress = DateTime.UtcNow;
        foreach (CopyFileOp file in CopyFiles)
        {
            copyIndex++;
            string source = UsbMirrorCore.JoinPath(file.SourceRoot, file.RelativePath);
            string destination = UsbMirrorCore.JoinPath(file.DestinationRoot, file.RelativePath);
            string parent = UsbMirrorCore.GetParentPath(destination);
            if (!string.IsNullOrEmpty(parent) &&
                !EnsureDirectory(parent, ensuredDirs, failedDirs, result))
            {
                result.CopyFailures++;
                continue;
            }
            string lastError = "";
            bool copied = false;
            for (int attempt = 1; attempt <= 3; attempt++)
            {
                try
                {
                    if (RetroArchiveNative.DirectoryExists(destination))
                    {
                        throw new IOException("destination is a folder");
                    }
                    bool timestampOk = RetroArchiveNative.CopyFileDataOnly(
                        source, destination, file.LastWriteTicksUtc, true);
                    if (!timestampOk)
                    {
                        result.TimestampWarnings++;
                    }
                    result.CopiedFiles++;
                    result.CopiedBytes += file.Length;
                    copied = true;
                    break;
                }
                catch (Exception ex)
                {
                    lastError = ex.Message;
                    if (attempt < 3)
                    {
                        Thread.Sleep(250);
                    }
                }
            }
            if (!copied)
            {
                result.CopyFailures++;
                Console.WriteLine("WARNING: Cannot copy " +
                    UsbMirrorCore.EscapePath(source) + " -> " +
                    UsbMirrorCore.EscapePath(destination) + " after 3 attempts: " + lastError);
            }
            DateTime now = DateTime.UtcNow;
            if ((now - lastCopyProgress) >= TimeSpan.FromSeconds(1.0) ||
                copyIndex == CopyFiles.Count)
            {
                lastCopyProgress = now;
                int percent = (int)Math.Floor((copyIndex * 100.0) / CopyFiles.Count);
                if (percent > 100)
                {
                    percent = 100;
                }
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Copying files: {0}/{1} ({2}%), {3}",
                    copyIndex, CopyFiles.Count, percent,
                    UsbMirrorCore.FormatBytesValue(result.CopiedBytes)));
            }
        }
        foreach (CopyDirOp dir in CopyDirs
            .OrderBy(d => d.Depth)
            .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
        {
            string destination = UsbMirrorCore.JoinPath(dir.DestinationRoot, dir.RelativePath);
            EnsureDirectory(destination, ensuredDirs, failedDirs, result);
        }
        return result;
    }

    private static bool EnsureDirectory(
        string path,
        HashSet<string> ensuredDirs,
        HashSet<string> failedDirs,
        UsbMirrorApplyResult result)
    {
        if (ensuredDirs.Contains(path))
        {
            return true;
        }
        if (failedDirs.Contains(path))
        {
            return false;
        }
        try
        {
            RetroArchiveNative.EnsureDirectory(path);
            ensuredDirs.Add(path);
            return true;
        }
        catch (Exception ex)
        {
            failedDirs.Add(path);
            result.FolderFailures++;
            Console.WriteLine("WARNING: Cannot create folder " +
                UsbMirrorCore.EscapePath(path) + ": " + ex.Message);
            return false;
        }
    }
}

public static class UsbMirrorCore
{
    private static readonly Regex NoUsbRegex =
        new Regex(@"^no_usb:\s*true\s*(#.*)?$", RegexOptions.Compiled);
    private static readonly DateTime ExFatMinTimestamp =
        new DateTime(1980, 1, 2, 0, 0, 0, DateTimeKind.Utc);
    private static readonly DateTime ExFatMaxTimestamp =
        new DateTime(2107, 12, 30, 0, 0, 0, DateTimeKind.Utc);

    public static string EscapePath(string value)
    {
        if (value == null)
        {
            return "";
        }
        return value.Replace("\r", "\\r").Replace("\n", "\\n").Replace("\t", "\\t");
    }

    public static string JoinPath(string basePath, string childPath)
    {
        if (string.IsNullOrEmpty(childPath))
        {
            return basePath;
        }
        char separator = Path.DirectorySeparatorChar;
        string normalizedChild = separator == '\\'
            ? childPath
            : childPath.Replace('\\', separator);
        if (basePath.EndsWith(separator.ToString()))
        {
            return basePath + normalizedChild;
        }
        return basePath + separator + normalizedChild;
    }

    public static string GetParentPath(string path)
    {
        int index = path.LastIndexOf('\\');
        int slashIndex = path.LastIndexOf('/');
        if (slashIndex > index)
        {
            index = slashIndex;
        }
        if (index < 0)
        {
            return "";
        }
        if (index == 2 && path.Length >= 3 && path[1] == ':')
        {
            return path.Substring(0, 3);
        }
        return path.Substring(0, index);
    }

    public static string FormatBytesValue(long bytes)
    {
        double value = bytes < 0 ? 0 : bytes;
        CultureInfo culture = CultureInfo.CurrentCulture;
        if (value >= 1073741824.0)
        {
            return string.Format(culture, "{0:N2} GB", value / 1073741824.0);
        }
        if (value >= 1048576.0)
        {
            return string.Format(culture, "{0:N1} MB", value / 1048576.0);
        }
        if (value >= 1024.0)
        {
            return string.Format(culture, "{0:N0} KB", value / 1024.0);
        }
        return string.Format(CultureInfo.InvariantCulture, "{0} B", (long)value);
    }

    private static bool IsIgnoredName(string name)
    {
        return name.StartsWith("_") || name.StartsWith(".") ||
            name == "@eaDir" || name == "#recycle";
    }

    private static bool IsRootMetadataDir(string name)
    {
        return name == "_logos" || name == "_tools";
    }

    private static bool IsMetadataMirrorPath(string relativePath)
    {
        string lower = relativePath.ToLowerInvariant();
        return lower == "_logos" || lower.StartsWith("_logos\\") ||
            lower == "_tools" || lower.StartsWith("_tools\\");
    }

    private static bool IsReparsePoint(FileSystemInfo info)
    {
        return (info.Attributes & FileAttributes.ReparsePoint) != 0;
    }

    private static bool FileExistsAndNotReparse(string path)
    {
        try
        {
            FileInfo info = new FileInfo(RetroArchiveNative.ToExtendedPath(path));
            if (!info.Exists)
            {
                return false;
            }
            return !IsReparsePoint(info);
        }
        catch
        {
            return false;
        }
    }

    private static bool MetaNoUsbTrue(string metaPath)
    {
        try
        {
            string extended = RetroArchiveNative.ToExtendedPath(metaPath);
            foreach (string line in File.ReadAllLines(extended))
            {
                string trimmed = line.TrimEnd();
                if (NoUsbRegex.IsMatch(trimmed))
                {
                    return true;
                }
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine("WARNING: Cannot read " + EscapePath(metaPath) + ": " + ex.Message);
        }
        return false;
    }

    public static List<UsbMirrorEntryInfo> DiscoverEntries(string rootPath, string location)
    {
        var reporter = new ProgressReporter();
        return DiscoverEntriesInternal(rootPath, location, reporter, location, null);
    }

    private static List<UsbMirrorEntryInfo> DiscoverEntriesInternal(
        string rootPath,
        string location,
        ProgressReporter reporter,
        string phase,
        HashSet<string> knownEntryPaths)
    {
        var results = new List<UsbMirrorEntryInfo>();
        var stopwatch = Stopwatch.StartNew();
        reporter.DiscoveryStart(phase);
        long directories = 0;
        var pending = new Stack<DirNode>();
        pending.Push(new DirNode { FullPath = rootPath, RelativePath = "" });
        while (pending.Count > 0)
        {
            DirNode current = pending.Pop();
            directories++;
            reporter.ReportDiscovery(phase, directories, results.Count, current.RelativePath, false);
            DirectoryInfo info;
            try
            {
                info = new DirectoryInfo(RetroArchiveNative.ToExtendedPath(current.FullPath));
            }
            catch (Exception ex)
            {
                reporter.Warning("Cannot scan directory " + EscapePath(current.FullPath) + ": " + ex.Message);
                continue;
            }
            List<DirectoryInfo> children;
            try
            {
                children = new List<DirectoryInfo>(info.EnumerateDirectories());
                children.Sort(delegate(DirectoryInfo a, DirectoryInfo b)
                {
                    return string.Compare(a.Name, b.Name, StringComparison.OrdinalIgnoreCase);
                });
            }
            catch (Exception ex)
            {
                reporter.Warning("Cannot scan directory " + EscapePath(current.FullPath) + ": " + ex.Message);
                continue;
            }
            foreach (DirectoryInfo child in children)
            {
                if (IsIgnoredName(child.Name))
                {
                    continue;
                }
                try
                {
                    if (IsReparsePoint(child))
                    {
                        continue;
                    }
                }
                catch
                {
                    continue;
                }
                string relative = string.IsNullOrEmpty(current.RelativePath)
                    ? child.Name
                    : current.RelativePath + "\\" + child.Name;
                string childFull = JoinPath(current.FullPath, child.Name);
                if (knownEntryPaths != null && knownEntryPaths.Contains(relative))
                {
                    results.Add(new UsbMirrorEntryInfo
                    {
                        FullPath = childFull,
                        RelativePath = relative,
                        Location = location,
                        NoUsb = false
                    });
                    continue;
                }
                string metaPath = JoinPath(childFull, "meta.yaml");
                if (FileExistsAndNotReparse(metaPath))
                {
                    results.Add(new UsbMirrorEntryInfo
                    {
                        FullPath = childFull,
                        RelativePath = relative,
                        Location = location,
                        NoUsb = MetaNoUsbTrue(metaPath)
                    });
                    continue;
                }
                pending.Push(new DirNode { FullPath = childFull, RelativePath = relative });
            }
        }
        stopwatch.Stop();
        reporter.DiscoveryComplete(phase, directories, results.Count, stopwatch.Elapsed);
        return results;
    }

    private class DirNode
    {
        public string FullPath;
        public string RelativePath;
    }

    private class DirWorkItem
    {
        public string FullPath;
        public string RelativePath;
        public bool AtRoot;
    }

    private static ScanTreeResult ScanTree(
        string rootPath,
        bool loose,
        int workers,
        ProgressState state,
        ProgressReporter reporter,
        HashSet<string> skipLooseEntries = null)
    {
        var result = new ScanTreeResult();
        if (!RetroArchiveNative.DirectoryExists(rootPath))
        {
            return result;
        }
        var queue = new ConcurrentQueue<DirWorkItem>();
        queue.Enqueue(new DirWorkItem { FullPath = rootPath, RelativePath = "", AtRoot = true });
        int[] pending = new int[] { 1 };
        int workerCount = workers < 1 ? 1 : workers;
        Action worker = delegate
        {
            while (true)
            {
                DirWorkItem node;
                if (queue.TryDequeue(out node))
                {
                    try
                    {
                        ProcessDirectory(node, loose, state, reporter, result, queue, pending, skipLooseEntries);
                    }
                    finally
                    {
                        Interlocked.Decrement(ref pending[0]);
                    }
                }
                else
                {
                    if (Thread.VolatileRead(ref pending[0]) == 0)
                    {
                        break;
                    }
                    Thread.Sleep(1);
                }
            }
        };
        if (workerCount <= 1)
        {
            worker();
        }
        else
        {
            var threads = new List<Thread>();
            for (int i = 0; i < workerCount; i++)
            {
                var thread = new Thread(new ThreadStart(worker));
                thread.IsBackground = true;
                threads.Add(thread);
                thread.Start();
            }
            foreach (Thread thread in threads)
            {
                thread.Join();
            }
        }
        return result;
    }

    private static void ProcessDirectory(
        DirWorkItem node,
        bool loose,
        ProgressState state,
        ProgressReporter reporter,
        ScanTreeResult result,
        ConcurrentQueue<DirWorkItem> queue,
        int[] pending,
        HashSet<string> skipLooseEntries)
    {
        DirectoryInfo info;
        try
        {
            info = new DirectoryInfo(RetroArchiveNative.ToExtendedPath(node.FullPath));
        }
        catch (Exception ex)
        {
            Interlocked.Increment(ref result.Warnings);
            reporter.Warning("Cannot scan directory " + EscapePath(node.RelativePath) + ": " + ex.Message);
            return;
        }
        if (loose)
        {
            state.EntryName = node.RelativePath;
        }
        try
        {
            foreach (FileInfo file in info.EnumerateFiles())
            {
                string relative = string.IsNullOrEmpty(node.RelativePath)
                    ? file.Name
                    : node.RelativePath + "\\" + file.Name;
                try
                {
                    if (loose && IsIgnoredName(file.Name))
                    {
                        continue;
                    }
                    if (IsReparsePoint(file))
                    {
                        continue;
                    }
                    var record = new FileRecord
                    {
                        RelativePath = relative,
                        Length = file.Length,
                        LastWriteTicksUtc = file.LastWriteTimeUtc.Ticks
                    };
                    result.Files[relative] = record;
                    Interlocked.Increment(ref result.FileCount);
                    Interlocked.Add(ref result.TotalBytes, record.Length);
                    long files = Interlocked.Increment(ref state.Files);
                    if ((files % 256) == 0)
                    {
                        reporter.Report(state, false);
                    }
                }
                catch (Exception ex)
                {
                    Interlocked.Increment(ref result.Warnings);
                    reporter.Warning("Cannot inspect file " + EscapePath(relative) + ": " + ex.Message);
                }
            }
        }
        catch (Exception ex)
        {
            Interlocked.Increment(ref result.Warnings);
            reporter.Warning("Cannot scan directory " + EscapePath(node.RelativePath) + ": " + ex.Message);
        }
        try
        {
            foreach (DirectoryInfo dir in info.EnumerateDirectories())
            {
                try
                {
                    if (IsReparsePoint(dir))
                    {
                        continue;
                    }
                    if (dir.Name == "@eaDir")
                    {
                        continue;
                    }
                    bool rootMetadata = loose && node.AtRoot && IsRootMetadataDir(dir.Name);
                    if (loose && !rootMetadata && IsIgnoredName(dir.Name))
                    {
                        continue;
                    }
                    string relative = string.IsNullOrEmpty(node.RelativePath)
                        ? dir.Name
                        : node.RelativePath + "\\" + dir.Name;
                    if (loose && skipLooseEntries != null && skipLooseEntries.Contains(relative))
                    {
                        continue;
                    }
                    string childFull = JoinPath(node.FullPath, dir.Name);
                    if (loose && FileExistsAndNotReparse(JoinPath(childFull, "meta.yaml")))
                    {
                        continue;
                    }
                    string[] parts = relative.Split('\\');
                    var dirRecord = new DirRecord
                    {
                        RelativePath = relative,
                        Depth = parts.Length
                    };
                    result.Dirs[relative] = dirRecord;
                    Interlocked.Increment(ref result.Folders);
                    Interlocked.Add(ref state.Folders, 1);
                    Interlocked.Increment(ref pending[0]);
                    queue.Enqueue(new DirWorkItem
                    {
                        FullPath = childFull,
                        RelativePath = relative,
                        AtRoot = false
                    });
                }
                catch (Exception ex)
                {
                    Interlocked.Increment(ref result.Warnings);
                    reporter.Warning("Cannot inspect directory " + EscapePath(dir.Name) + ": " + ex.Message);
                }
            }
        }
        catch (Exception ex)
        {
            Interlocked.Increment(ref result.Warnings);
            reporter.Warning("Cannot scan directory " + EscapePath(node.RelativePath) + ": " + ex.Message);
        }
    }

    private static DateTime NormalizeTimestamp(long ticks)
    {
        DateTime utc = new DateTime(ticks, DateTimeKind.Utc);
        if (utc < ExFatMinTimestamp)
        {
            return ExFatMinTimestamp;
        }
        if (utc > ExFatMaxTimestamp)
        {
            return ExFatMaxTimestamp;
        }
        return utc;
    }

    private static void AssertNoEntryConflicts(List<UsbMirrorEntryInfo> entries)
    {
        var seen = new Dictionary<string, UsbMirrorEntryInfo>(StringComparer.OrdinalIgnoreCase);
        var duplicates = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (UsbMirrorEntryInfo entry in entries)
        {
            if (seen.ContainsKey(entry.RelativePath))
            {
                duplicates.Add(entry.RelativePath);
            }
            else
            {
                seen[entry.RelativePath] = entry;
            }
        }
        if (duplicates.Count > 0)
        {
            throw new InvalidOperationException(
                "Entry path exists in both Local and Cloud; resolve conflicts before mirroring: " +
                string.Join(", ", duplicates.ToArray()));
        }
    }

    public static UsbMirrorPlan Analyze(UsbMirrorOptions options)
    {
        var plan = new UsbMirrorPlan();
        var stopwatch = Stopwatch.StartNew();
        var reporter = new ProgressReporter();
        plan.MirrorMode = options.MirrorMode;
        plan.UsbOnly = options.UsbOnly;
        plan.TargetRoot = options.TargetRoot;
        int workers = options.ScanWorkers < 1 ? 4 : options.ScanWorkers;

        var localEntries = options.IncludeLocal
            ? (options.LocalEntries != null
                ? new List<UsbMirrorEntryInfo>(options.LocalEntries)
                : DiscoverEntriesInternal(options.Source, "local", reporter, "local", null))
            : new List<UsbMirrorEntryInfo>();
        var cloudEntries = options.IncludeCloud
            ? (options.CloudEntries != null
                ? new List<UsbMirrorEntryInfo>(options.CloudEntries)
                : DiscoverEntriesInternal(options.CloudSource, "cloud", reporter, "cloud", null))
            : new List<UsbMirrorEntryInfo>();
        var allEntries = new List<UsbMirrorEntryInfo>();
        allEntries.AddRange(localEntries);
        allEntries.AddRange(cloudEntries);
        if (options.IncludeLocal && options.IncludeCloud)
        {
            AssertNoEntryConflicts(allEntries);
        }

        var includedEntries = new List<UsbMirrorEntryInfo>();
        var excludedEntries = new List<UsbMirrorEntryInfo>();
        foreach (UsbMirrorEntryInfo entry in allEntries)
        {
            if (options.IncludeNoUsb || !entry.NoUsb)
            {
                includedEntries.Add(entry);
            }
            else
            {
                excludedEntries.Add(entry);
            }
        }
        plan.ExcludedCount = excludedEntries.Count;
        var excludedKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (UsbMirrorEntryInfo entry in excludedEntries)
        {
            excludedKeys.Add(entry.RelativePath.ToLowerInvariant());
        }

        var sourceEntryKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (UsbMirrorEntryInfo entry in allEntries)
        {
            sourceEntryKeys.Add(entry.RelativePath.ToLowerInvariant());
        }
        var targetEntries = RetroArchiveNative.DirectoryExists(options.TargetRoot)
            ? DiscoverEntriesInternal(options.TargetRoot, "target", reporter, "target", sourceEntryKeys)
            : new List<UsbMirrorEntryInfo>();
        var targetMap = new Dictionary<string, UsbMirrorEntryInfo>(StringComparer.OrdinalIgnoreCase);
        foreach (UsbMirrorEntryInfo entry in targetEntries)
        {
            targetMap[entry.RelativePath.ToLowerInvariant()] = entry;
        }
        var looseEntrySkipDirs = new HashSet<string>(sourceEntryKeys, StringComparer.OrdinalIgnoreCase);
        var matchedTargetKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var targetState = new ProgressState
        {
            Phase = "Target entries",
            TotalEntries = targetEntries.Count,
            LooseMode = false
        };
        int targetScanned = 0;
        long targetFiles = 0;
        long targetBytes = 0;
        var targetTimer = new Stopwatch();

        var copyRows = new List<UsbMirrorEntryRow>();
        var deleteRows = new List<UsbMirrorEntryRow>();

        if (includedEntries.Count > 0)
        {
            ProcessSourceEntries(
                options, includedEntries, targetMap, matchedTargetKeys, options.TargetRoot,
                workers, reporter, plan, copyRows, deleteRows, targetState, ref targetScanned,
                ref targetFiles, ref targetBytes, targetTimer);
        }

        if (targetEntries.Count > 0)
        {
            var staleKeys = new List<string>();
            foreach (UsbMirrorEntryInfo targetEntry in targetEntries)
            {
                string key = targetEntry.RelativePath.ToLowerInvariant();
                if (!matchedTargetKeys.Contains(key))
                {
                    staleKeys.Add(key);
                }
            }
            staleKeys.Sort(StringComparer.OrdinalIgnoreCase);
            if (options.MirrorMode && staleKeys.Count > 0)
            {
                reporter.PhaseStart(string.Format(CultureInfo.InvariantCulture,
                    "Scanning Target entries ({0} entries)...", staleKeys.Count));
            }
            foreach (string key in staleKeys)
            {
                UsbMirrorEntryInfo targetEntry = targetMap[key];
                if (!options.MirrorMode)
                {
                    continue;
                }
                targetScanned++;
                targetState.CurrentEntry = targetScanned;
                targetState.EntryName = targetEntry.RelativePath;
                reporter.Report(targetState, true);
                targetTimer.Start();
                ScanTreeResult scan = ScanTree(
                    targetEntry.FullPath, false, workers, targetState, reporter);
                targetTimer.Stop();
                targetFiles += scan.FileCount;
                targetBytes += scan.TotalBytes;
                plan.ScanWarnings += scan.Warnings;
                string reason = excludedKeys.Contains(key) ? "no_usb excluded" : "not in selected sources";
                deleteRows.Add(new UsbMirrorEntryRow
                {
                    RelativePath = targetEntry.RelativePath,
                    Reason = reason,
                    FileCount = (int)scan.FileCount,
                    Bytes = scan.TotalBytes
                });
                plan.StaleEntries.Add(new StaleEntryOp
                {
                    FullPath = targetEntry.FullPath,
                    RelativePath = targetEntry.RelativePath
                });
            }
        }
        if (options.MirrorMode && targetEntries.Count > 0)
        {
            reporter.PhaseComplete("Target entries", targetScanned, targetFiles, targetTimer.Elapsed);
        }

        if (!options.UsbOnly)
        {
            BuildLoosePlan(options, workers, reporter, plan, copyRows, deleteRows, looseEntrySkipDirs);
        }

        plan.CopyLocalRows = copyRows
            .Where(r => r.Location == "local")
            .OrderBy(r => r.RelativePath, StringComparer.OrdinalIgnoreCase)
            .ToList();
        plan.CopyCloudRows = copyRows
            .Where(r => r.Location == "cloud")
            .OrderBy(r => r.RelativePath, StringComparer.OrdinalIgnoreCase)
            .ToList();
        plan.DeleteRows = deleteRows
            .OrderBy(r => r.RelativePath, StringComparer.OrdinalIgnoreCase)
            .ToList();
        plan.CopyLocalFiles = SumFileCount(plan.CopyLocalRows);
        plan.CopyLocalBytes = SumBytes(plan.CopyLocalRows);
        plan.CopyCloudFiles = SumFileCount(plan.CopyCloudRows);
        plan.CopyCloudBytes = SumBytes(plan.CopyCloudRows);
        plan.TotalCopyFiles = plan.CopyLocalFiles + plan.CopyCloudFiles;
        plan.TotalCopyBytes = plan.CopyLocalBytes + plan.CopyCloudBytes;
        plan.TotalDeleteFiles = SumFileCount(plan.DeleteRows);
        plan.TotalDeleteBytes = SumBytes(plan.DeleteRows);
        plan.AnalysisSeconds = stopwatch.Elapsed.TotalSeconds;
        return plan;
    }

    private static void ProcessSourceEntries(
        UsbMirrorOptions options,
        List<UsbMirrorEntryInfo> includedEntries,
        Dictionary<string, UsbMirrorEntryInfo> targetMap,
        HashSet<string> matchedTargetKeys,
        string targetRoot,
        int workers,
        ProgressReporter reporter,
        UsbMirrorPlan plan,
        List<UsbMirrorEntryRow> copyRows,
        List<UsbMirrorEntryRow> deleteRows,
        ProgressState targetState,
        ref int targetScanned,
        ref long targetFiles,
        ref long targetBytes,
        Stopwatch targetTimer)
    {
        foreach (string location in new[] { "local", "cloud" })
        {
            var phaseEntries = includedEntries
                .Where(e => e.Location == location)
                .OrderBy(e => e.RelativePath, StringComparer.OrdinalIgnoreCase)
                .ToList();
            if (phaseEntries.Count == 0)
            {
                continue;
            }
            string phaseName = location == "local" ? "Local entries" : "Cloud entries";
            var state = new ProgressState
            {
                Phase = phaseName,
                TotalEntries = phaseEntries.Count,
                LooseMode = false
            };
            reporter.PhaseStart(string.Format(CultureInfo.InvariantCulture,
                "Scanning {0} ({1} entries)...", phaseName, phaseEntries.Count));
            var timer = Stopwatch.StartNew();
            int index = 0;
            foreach (UsbMirrorEntryInfo sourceEntry in phaseEntries)
            {
                index++;
                state.CurrentEntry = index;
                state.EntryName = sourceEntry.RelativePath;
                reporter.Report(state, true);
                ScanTreeResult sourceScan = ScanTree(
                    sourceEntry.FullPath, false, workers, state, reporter);
                plan.ScanWarnings += sourceScan.Warnings;

                string key = sourceEntry.RelativePath.ToLowerInvariant();
                UsbMirrorEntryInfo targetEntry;
                bool targetExists = targetMap.TryGetValue(key, out targetEntry);
                ScanTreeResult targetScan = null;
                if (targetExists)
                {
                    matchedTargetKeys.Add(key);
                    targetScanned++;
                    targetState.CurrentEntry = targetScanned;
                    targetState.EntryName = targetEntry.RelativePath;
                    reporter.Report(targetState, true);
                    targetTimer.Start();
                    targetScan = ScanTree(
                        targetEntry.FullPath, false, workers, targetState, reporter);
                    targetTimer.Stop();
                    targetFiles += targetScan.FileCount;
                    targetBytes += targetScan.TotalBytes;
                    plan.ScanWarnings += targetScan.Warnings;
                }
                CompareEntry(
                    options, targetRoot, sourceEntry, sourceScan, targetExists,
                    targetScan, plan, copyRows, deleteRows);
                reporter.Report(state, false);
            }
            timer.Stop();
            reporter.PhaseComplete(phaseName, phaseEntries.Count, Interlocked.Read(ref state.Files), timer.Elapsed);
        }
    }

    private static void CompareEntry(
        UsbMirrorOptions options,
        string targetRoot,
        UsbMirrorEntryInfo sourceEntry,
        ScanTreeResult sourceScan,
        bool targetExists,
        ScanTreeResult targetScan,
        UsbMirrorPlan plan,
        List<UsbMirrorEntryRow> copyRows,
        List<UsbMirrorEntryRow> deleteRows)
    {
        string entryDestRoot = JoinPath(targetRoot, sourceEntry.RelativePath);
        int copyFileCount = 0;
        long copyBytes = 0;
        int newCount = 0;
        int updateCount = 0;
        var entryCopyFiles = new List<CopyFileOp>();
        var sourceKeys = new List<string>(sourceScan.Files.Keys);
        sourceKeys.Sort(delegate(string a, string b)
        {
            bool aMeta = string.Equals(a, "meta.yaml", StringComparison.OrdinalIgnoreCase);
            bool bMeta = string.Equals(b, "meta.yaml", StringComparison.OrdinalIgnoreCase);
            if (aMeta != bMeta)
            {
                return aMeta ? -1 : 1;
            }
            return string.Compare(a, b, StringComparison.OrdinalIgnoreCase);
        });
        foreach (string key in sourceKeys)
        {
            FileRecord sourceFile = sourceScan.Files[key];
            DateTime sourceTimestamp = NormalizeTimestamp(sourceFile.LastWriteTicksUtc);
            bool needsCopy = true;
            FileRecord targetFile;
            if (targetExists && targetScan.Files.TryGetValue(key, out targetFile))
            {
                DateTime targetTimestamp = new DateTime(targetFile.LastWriteTicksUtc, DateTimeKind.Utc);
                double deltaSeconds = Math.Abs((sourceTimestamp - targetTimestamp).TotalSeconds);
                if (sourceFile.Length == targetFile.Length && deltaSeconds <= 2.0)
                {
                    needsCopy = false;
                }
                else
                {
                    updateCount++;
                }
            }
            else
            {
                newCount++;
            }
            if (needsCopy)
            {
                copyFileCount++;
                copyBytes += sourceFile.Length;
                entryCopyFiles.Add(new CopyFileOp
                {
                    SourceRoot = sourceEntry.FullPath,
                    DestinationRoot = entryDestRoot,
                    RelativePath = sourceFile.RelativePath,
                    Length = sourceFile.Length,
                    LastWriteTicksUtc = sourceTimestamp.Ticks
                });
            }
        }

        var missingDirs = new List<DirRecord>();
        var sourceDirKeys = new List<string>(sourceScan.Dirs.Keys);
        sourceDirKeys.Sort(StringComparer.OrdinalIgnoreCase);
        foreach (string dirKey in sourceDirKeys)
        {
            DirRecord dir = sourceScan.Dirs[dirKey];
            if (!targetExists || !targetScan.Dirs.ContainsKey(dirKey))
            {
                missingDirs.Add(dir);
            }
        }

        if (!targetExists || copyFileCount > 0 || missingDirs.Count > 0)
        {
            copyRows.Add(new UsbMirrorEntryRow
            {
                RelativePath = sourceEntry.RelativePath,
                Location = sourceEntry.Location,
                FileCount = copyFileCount,
                Bytes = copyBytes,
                NewCount = newCount,
                UpdateCount = updateCount
            });
            plan.CopyFiles.AddRange(entryCopyFiles);
            foreach (DirRecord dir in missingDirs)
            {
                plan.CopyDirs.Add(new CopyDirOp
                {
                    DestinationRoot = entryDestRoot,
                    RelativePath = dir.RelativePath,
                    Depth = dir.Depth
                });
            }
        }

        if (options.MirrorMode && targetExists)
        {
            int deleteFileCount = 0;
            long deleteFileBytes = 0;
            var targetFileKeys = new List<string>(targetScan.Files.Keys);
            targetFileKeys.Sort(StringComparer.OrdinalIgnoreCase);
            foreach (string key in targetFileKeys)
            {
                if (sourceScan.Files.ContainsKey(key))
                {
                    continue;
                }
                FileRecord targetFile = targetScan.Files[key];
                deleteFileCount++;
                deleteFileBytes += targetFile.Length;
                plan.EntryDeleteFiles.Add(new DeleteFileOp
                {
                    Root = targetEntryRoot(targetScan, targetRoot, sourceEntry),
                    RelativePath = targetFile.RelativePath
                });
            }
            int deleteDirCount = 0;
            var targetDirKeys = new List<string>(targetScan.Dirs.Keys);
            targetDirKeys.Sort(StringComparer.OrdinalIgnoreCase);
            foreach (string dirKey in targetDirKeys)
            {
                if (sourceScan.Dirs.ContainsKey(dirKey))
                {
                    continue;
                }
                DirRecord dir = targetScan.Dirs[dirKey];
                deleteDirCount++;
                plan.EntryDeleteDirs.Add(new DeleteDirOp
                {
                    Root = targetEntryRoot(targetScan, targetRoot, sourceEntry),
                    RelativePath = dir.RelativePath,
                    Depth = dir.Depth
                });
            }
            if (deleteFileCount > 0 || deleteDirCount > 0)
            {
                deleteRows.Add(new UsbMirrorEntryRow
                {
                    RelativePath = sourceEntry.RelativePath,
                    Reason = "extra files in target",
                    FileCount = deleteFileCount,
                    Bytes = deleteFileBytes
                });
            }
        }
    }

    private static string targetEntryRoot(
        ScanTreeResult targetScan, string targetRoot, UsbMirrorEntryInfo sourceEntry)
    {
        return JoinPath(targetRoot, sourceEntry.RelativePath);
    }

    private static void BuildLoosePlan(
        UsbMirrorOptions options,
        int workers,
        ProgressReporter reporter,
        UsbMirrorPlan plan,
        List<UsbMirrorEntryRow> copyRows,
        List<UsbMirrorEntryRow> deleteRows,
        HashSet<string> looseEntrySkipDirs)
    {
        var sourceFiles = new Dictionary<string, FileRecord>(StringComparer.OrdinalIgnoreCase);
        var sourceDirs = new Dictionary<string, DirRecord>(StringComparer.OrdinalIgnoreCase);
        var roots = new List<KeyValuePair<string, string>>();
        if (options.IncludeLocal)
        {
            roots.Add(new KeyValuePair<string, string>(options.Source, "local"));
        }
        if (options.IncludeCloud)
        {
            roots.Add(new KeyValuePair<string, string>(options.CloudSource, "cloud"));
        }
        foreach (KeyValuePair<string, string> rootPair in roots)
        {
            string location = rootPair.Value;
            string rootPath = rootPair.Key;
            string phase = "Loose files (" + location + ")";
            reporter.PhaseStart("Scanning loose files (" + location + ")...");
            var state = new ProgressState
            {
                Phase = phase,
                LooseMode = true
            };
            ScanTreeResult tree = ScanTree(rootPath, true, workers, state, reporter);
            plan.ScanWarnings += tree.Warnings;
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  {0} files, {1} folders", tree.FileCount, tree.Dirs.Count));
            var dirKeys = new List<string>(tree.Dirs.Keys);
            dirKeys.Sort(StringComparer.OrdinalIgnoreCase);
            foreach (string key in dirKeys)
            {
                DirRecord dir = tree.Dirs[key];
                if (sourceFiles.ContainsKey(key))
                {
                    throw new InvalidOperationException(
                        "Path is a folder in one location and a file in another: " + dir.RelativePath);
                }
                if (!sourceDirs.ContainsKey(key))
                {
                    dir.Location = location;
                    sourceDirs[key] = dir;
                }
            }
            var fileKeys = new List<string>(tree.Files.Keys);
            fileKeys.Sort(StringComparer.OrdinalIgnoreCase);
            foreach (string key in fileKeys)
            {
                FileRecord file = tree.Files[key];
                if (sourceDirs.ContainsKey(key))
                {
                    throw new InvalidOperationException(
                        "Path is a file in one location and a folder in another: " + file.RelativePath);
                }
                FileRecord existing;
                if (sourceFiles.TryGetValue(key, out existing))
                {
                    if (IsMetadataMirrorPath(file.RelativePath))
                    {
                        if (location != "cloud")
                        {
                            continue;
                        }
                    }
                    else
                    {
                        throw new InvalidOperationException(
                            "Loose file exists in both Local and Cloud: " + file.RelativePath);
                    }
                }
                file.Root = rootPath;
                file.Location = location;
                sourceFiles[key] = file;
            }
        }

        reporter.PhaseStart("Scanning loose files (target)...");
        var targetState = new ProgressState
        {
            Phase = "Loose files (target)",
            LooseMode = true
        };
        ScanTreeResult targetTree = ScanTree(
            options.TargetRoot, true, workers, targetState, reporter, looseEntrySkipDirs);
        plan.ScanWarnings += targetTree.Warnings;
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "  {0} files, {1} folders", targetTree.FileCount, targetTree.Dirs.Count));

        var copyLooseFiles = new List<CopyFileOp>();
        int localCount = 0;
        long localBytes = 0;
        int cloudCount = 0;
        long cloudBytes = 0;
        var sourceFileKeys = new List<string>(sourceFiles.Keys);
        sourceFileKeys.Sort(StringComparer.OrdinalIgnoreCase);
        foreach (string key in sourceFileKeys)
        {
            FileRecord sourceFile = sourceFiles[key];
            DateTime sourceTimestamp = NormalizeTimestamp(sourceFile.LastWriteTicksUtc);
            bool needsCopy = true;
            FileRecord targetFile;
            if (targetTree.Files.TryGetValue(key, out targetFile))
            {
                DateTime targetTimestamp = new DateTime(targetFile.LastWriteTicksUtc, DateTimeKind.Utc);
                double deltaSeconds = Math.Abs((sourceTimestamp - targetTimestamp).TotalSeconds);
                if (sourceFile.Length == targetFile.Length && deltaSeconds <= 2.0)
                {
                    needsCopy = false;
                }
            }
            if (!needsCopy)
            {
                continue;
            }
            copyLooseFiles.Add(new CopyFileOp
            {
                SourceRoot = sourceFile.Root,
                DestinationRoot = options.TargetRoot,
                RelativePath = sourceFile.RelativePath,
                Length = sourceFile.Length,
                LastWriteTicksUtc = sourceTimestamp.Ticks
            });
            if (sourceFile.Location == "local")
            {
                localCount++;
                localBytes += sourceFile.Length;
            }
            else
            {
                cloudCount++;
                cloudBytes += sourceFile.Length;
            }
        }
        if (localCount > 0)
        {
            copyRows.Add(new UsbMirrorEntryRow
            {
                RelativePath = "(loose files)",
                Location = "local",
                FileCount = localCount,
                Bytes = localBytes,
                NewCount = localCount,
                UpdateCount = 0
            });
        }
        if (cloudCount > 0)
        {
            copyRows.Add(new UsbMirrorEntryRow
            {
                RelativePath = "(loose files)",
                Location = "cloud",
                FileCount = cloudCount,
                Bytes = cloudBytes,
                NewCount = cloudCount,
                UpdateCount = 0
            });
        }
        plan.CopyFiles.AddRange(copyLooseFiles);

        foreach (DirRecord dir in sourceDirs.Values
            .OrderBy(d => d.Depth)
            .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
        {
            plan.CopyDirs.Add(new CopyDirOp
            {
                DestinationRoot = options.TargetRoot,
                RelativePath = dir.RelativePath,
                Depth = dir.Depth
            });
        }

        if (!options.MirrorMode)
        {
            return;
        }
        var sourceDirKeys = new HashSet<string>(sourceDirs.Keys, StringComparer.OrdinalIgnoreCase);
        var staleFiles = new List<FileRecord>();
        var targetFileKeys = new List<string>(targetTree.Files.Keys);
        targetFileKeys.Sort(StringComparer.OrdinalIgnoreCase);
        long staleBytes = 0;
        foreach (string key in targetFileKeys)
        {
            if (sourceFiles.ContainsKey(key))
            {
                continue;
            }
            FileRecord targetFile = targetTree.Files[key];
            staleFiles.Add(targetFile);
            staleBytes += targetFile.Length;
            plan.LooseDeleteFiles.Add(new DeleteFileOp
            {
                Root = options.TargetRoot,
                RelativePath = targetFile.RelativePath,
                LogDelete = true
            });
        }
        var targetDirKeys = new List<string>(targetTree.Dirs.Keys);
        targetDirKeys.Sort(StringComparer.OrdinalIgnoreCase);
        foreach (string key in targetDirKeys)
        {
            if (sourceDirKeys.Contains(key))
            {
                continue;
            }
            DirRecord dir = targetTree.Dirs[key];
            plan.LooseDeleteDirs.Add(new DeleteDirOp
            {
                Root = options.TargetRoot,
                RelativePath = dir.RelativePath,
                Depth = dir.Depth,
                LogEmpty = true
            });
        }
        if (staleFiles.Count > 0 || plan.LooseDeleteDirs.Count > 0)
        {
            deleteRows.Add(new UsbMirrorEntryRow
            {
                RelativePath = "(loose files)",
                Reason = "stale loose files",
                FileCount = staleFiles.Count,
                Bytes = staleBytes
            });
        }
    }

    private static int SumFileCount(List<UsbMirrorEntryRow> rows)
    {
        int total = 0;
        foreach (UsbMirrorEntryRow row in rows)
        {
            total += row.FileCount;
        }
        return total;
    }

    private static long SumBytes(List<UsbMirrorEntryRow> rows)
    {
        long total = 0;
        foreach (UsbMirrorEntryRow row in rows)
        {
            total += row.Bytes;
        }
        return total;
    }
}
