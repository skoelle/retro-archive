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
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateFileW(
        string lpFileName,
        uint dwDesiredAccess,
        uint dwShareMode,
        IntPtr lpSecurityAttributes,
        uint dwCreationDisposition,
        uint dwFlagsAndAttributes,
        IntPtr hTemplateFile);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool ReadFile(
        IntPtr hFile,
        byte[] lpBuffer,
        uint nNumberOfBytesToRead,
        out uint lpNumberOfBytesRead,
        IntPtr lpOverlapped);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool WriteFile(
        IntPtr hFile,
        byte[] lpBuffer,
        uint nNumberOfBytesToWrite,
        out uint lpNumberOfBytesWritten,
        IntPtr lpOverlapped);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetFileTime(
        IntPtr hFile,
        IntPtr lpCreationTime,
        IntPtr lpLastAccessTime,
        ref FILETIME lpLastWriteTime);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);

    [StructLayout(LayoutKind.Sequential)]
    private struct FILETIME
    {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }

    private const uint GENERIC_READ = 0x80000000;
    private const uint GENERIC_WRITE = 0x40000000;
    private const uint FILE_SHARE_READ = 0x00000001;
    private const uint CREATE_ALWAYS = 2;
    private const uint OPEN_EXISTING = 3;
    private const uint FILE_ATTRIBUTE_NORMAL = 0x00000080;
    private static readonly IntPtr InvalidHandleValue = new IntPtr(-1);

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
        return CopyFileDataOnly(source, destination, lastWriteTicks, setTimestamp, null, null);
    }

    public static bool CopyFileDataOnly(
        string source,
        string destination,
        long lastWriteTicks,
        bool setTimestamp,
        Action<long> onProgress)
    {
        return CopyFileDataOnly(source, destination, lastWriteTicks, setTimestamp, onProgress, null);
    }

    public static bool CopyFileDataOnly(
        string source,
        string destination,
        long lastWriteTicks,
        bool setTimestamp,
        Action<long> onProgress,
        byte[] buffer)
    {
        if (buffer == null || buffer.Length == 0)
        {
            buffer = new byte[1048576];
        }
        string sourcePath = ToExtendedPath(source);
        string destinationPath = ToExtendedPath(destination);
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
        if (Path.DirectorySeparatorChar == '/')
        {
            using (var src = new FileStream(sourcePath, FileMode.Open, FileAccess.Read,
                FileShare.Read, 4096, FileOptions.SequentialScan))
            using (var dst = new FileStream(destinationPath, FileMode.Create, FileAccess.Write,
                FileShare.None, 4096, FileOptions.SequentialScan))
            {
                long copied = 0;
                int read;
                while ((read = src.Read(buffer, 0, buffer.Length)) > 0)
                {
                    dst.Write(buffer, 0, read);
                    copied += read;
                    if (onProgress != null)
                    {
                        onProgress(copied);
                    }
                }
            }
            if (setTimestamp)
            {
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

        IntPtr sourceHandle = InvalidHandleValue;
        IntPtr destinationHandle = InvalidHandleValue;
        try
        {
            sourceHandle = CreateFileW(sourcePath, GENERIC_READ, FILE_SHARE_READ,
                IntPtr.Zero, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
            if (sourceHandle == InvalidHandleValue)
            {
                throw new IOException("Win32 error " + Marshal.GetLastWin32Error());
            }
            destinationHandle = CreateFileW(destinationPath, GENERIC_WRITE, 0,
                IntPtr.Zero, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
            if (destinationHandle == InvalidHandleValue)
            {
                int openError = Marshal.GetLastWin32Error();
                ClearBlockingAttributes(destinationPath);
                destinationHandle = CreateFileW(destinationPath, GENERIC_WRITE, 0,
                    IntPtr.Zero, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
                if (destinationHandle == InvalidHandleValue)
                {
                    if (Directory.Exists(destinationPath))
                    {
                        throw new IOException("destination is a folder");
                    }
                    throw new IOException("Win32 error " + Marshal.GetLastWin32Error() +
                        " (initial " + openError + ")");
                }
            }
            long copied = 0;
            while (true)
            {
                uint read;
                if (!ReadFile(sourceHandle, buffer, (uint)buffer.Length, out read, IntPtr.Zero))
                {
                    int readError = Marshal.GetLastWin32Error();
                    if (readError == 38)
                    {
                        break;
                    }
                    throw new IOException("Win32 error " + readError);
                }
                if (read == 0)
                {
                    break;
                }
                uint written;
                if (!WriteFile(destinationHandle, buffer, read, out written, IntPtr.Zero))
                {
                    throw new IOException("Win32 error " + Marshal.GetLastWin32Error());
                }
                if (written != read)
                {
                    throw new IOException("short write: " + written + " of " + read);
                }
                copied += read;
                if (onProgress != null)
                {
                    onProgress(copied);
                }
            }
            if (setTimestamp)
            {
                long fileTime = target.ToFileTimeUtc();
                FILETIME ft = new FILETIME
                {
                    dwLowDateTime = (uint)(fileTime & 0xFFFFFFFFL),
                    dwHighDateTime = (uint)(fileTime >> 32)
                };
                if (!SetFileTime(destinationHandle, IntPtr.Zero, IntPtr.Zero, ref ft))
                {
                    return false;
                }
            }
            return true;
        }
        finally
        {
            if (destinationHandle != InvalidHandleValue)
            {
                CloseHandle(destinationHandle);
            }
            if (sourceHandle != InvalidHandleValue)
            {
                CloseHandle(sourceHandle);
            }
        }
    }

    public static bool DeleteFileForce(string path)
    {
        if (Path.DirectorySeparatorChar == '/')
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
            return true;
        }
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

    private static void DeleteDirectoryTree(string extendedPath, Action<string> onItem)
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
            if (onItem != null)
            {
                onItem(file);
            }
        }
        string[] directories = Directory.GetDirectories(extendedPath);
        foreach (string directory in directories)
        {
            DeleteDirectoryTree(directory, onItem);
            ClearBlockingAttributes(directory);
            if (!RemoveDirectoryW(directory))
            {
                int code = Marshal.GetLastWin32Error();
                if (code != 2 && code != 3)
                {
                    throw new IOException("Win32 error " + code + " removing " + directory);
                }
            }
            if (onItem != null)
            {
                onItem(directory);
            }
        }
    }

    public static bool DeleteDirectoryForce(string path)
    {
        return DeleteDirectoryForce(path, null);
    }

    private static void DeleteDirectoryTreePortable(string path, Action<string> onItem)
    {
        foreach (string file in Directory.GetFiles(path))
        {
            File.Delete(file);
            if (onItem != null)
            {
                onItem(file);
            }
        }
        foreach (string directory in Directory.GetDirectories(path))
        {
            DeleteDirectoryTreePortable(directory, onItem);
            Directory.Delete(directory, false);
            if (onItem != null)
            {
                onItem(directory);
            }
        }
    }

    public static bool DeleteDirectoryForce(string path, Action<string> onItem)
    {
        if (Path.DirectorySeparatorChar == '/')
        {
            if (Directory.Exists(path))
            {
                DeleteDirectoryTreePortable(path, onItem);
                Directory.Delete(path, false);
                if (onItem != null)
                {
                    onItem(path);
                }
            }
            return true;
        }
        string extended = ToExtendedPath(path);
        if (!Directory.Exists(extended))
        {
            return true;
        }
        DeleteDirectoryTree(extended, onItem);
        ClearBlockingAttributes(extended);
        if (!RemoveDirectoryW(extended))
        {
            int code = Marshal.GetLastWin32Error();
            if (code != 2 && code != 3)
            {
                throw new IOException("Win32 error " + code);
            }
        }
        if (onItem != null)
        {
            onItem(extended);
        }
        return true;
    }

    public static bool DeleteEmptyDirectory(string path)
    {
        if (Path.DirectorySeparatorChar == '/')
        {
            if (Directory.Exists(path))
            {
                Directory.Delete(path, false);
            }
            return true;
        }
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
    private DateTime lastBarProgress = DateTime.MinValue;
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly TimeSpan interval = TimeSpan.FromSeconds(1.0);
    private readonly TimeSpan barInterval = TimeSpan.FromMilliseconds(250);
    private bool barActive;
    private int lastBarWidth;
    private bool? barSupported;

    private bool CanUseBar()
    {
        if (barSupported.HasValue)
        {
            return barSupported.Value;
        }
        try
        {
            barSupported = !Console.IsOutputRedirected && !Console.IsErrorRedirected;
        }
        catch
        {
            barSupported = false;
        }
        return barSupported.Value;
    }

    private void ClearBarLocked()
    {
        if (!barActive)
        {
            return;
        }
        Console.Write("\r" + new string(' ', lastBarWidth) + "\r");
        barActive = false;
        lastBarWidth = 0;
    }

    private void WriteLineLocked(string message)
    {
        ClearBarLocked();
        Console.WriteLine(message);
    }

    public void WriteLine(string message)
    {
        lock (sync)
        {
            WriteLineLocked(message);
        }
    }

    public void Warning(string message)
    {
        lock (sync)
        {
            WriteLineLocked("WARNING: " + message);
        }
    }

    public void PhaseStart(string title)
    {
        lock (sync)
        {
            WriteLineLocked(title);
            lastProgress = DateTime.UtcNow;
        }
    }

    public bool ReportLine(string message, bool force)
    {
        lock (sync)
        {
            DateTime now = DateTime.UtcNow;
            if (!force && (now - lastProgress) < interval)
            {
                return false;
            }
            lastProgress = now;
            WriteLineLocked(message);
            return true;
        }
    }

    public bool ReportProgress(
        string lineMessage,
        string barLabel,
        double fraction,
        string detail,
        bool force)
    {
        lock (sync)
        {
            DateTime now = DateTime.UtcNow;
            if (CanUseBar())
            {
                if (!force && (now - lastBarProgress) < barInterval)
                {
                    return false;
                }
                lastBarProgress = now;
                lastProgress = now;
                WriteBarLocked(barLabel, fraction, detail);
                return true;
            }
            if (!force && (now - lastProgress) < interval)
            {
                return false;
            }
            lastProgress = now;
            WriteLineLocked(lineMessage);
            return true;
        }
    }

    private void WriteBarLocked(string barLabel, double fraction, string detail)
    {
        int width = 120;
        try
        {
            int windowWidth = Console.WindowWidth;
            if (windowWidth >= 40)
            {
                width = windowWidth;
            }
        }
        catch
        {
        }
        if (width > 160)
        {
            width = 160;
        }
        int barWidth = Math.Min(16, Math.Max(8, width / 7));
        string percentage = fraction < 0
            ? " .."
            : string.Format(CultureInfo.InvariantCulture, "{0,3}%",
                (int)Math.Floor(Math.Max(0.0, Math.Min(1.0, fraction)) * 100.0));
        if (fraction < 0)
        {
            barWidth = Math.Max(8, barWidth);
        }
        int prefixLength = barLabel.Length + 3 + barWidth + 1 + percentage.Length + 1;
        int detailWidth = width - prefixLength;
        if (detailWidth < 8)
        {
            int reduce = 8 - detailWidth;
            barWidth = Math.Max(6, barWidth - reduce);
            prefixLength = barLabel.Length + 3 + barWidth + 1 + percentage.Length + 1;
            detailWidth = Math.Max(0, width - prefixLength);
        }
        string bar;
        if (fraction < 0)
        {
            int position = (int)((clock.ElapsedMilliseconds / 250) % barWidth);
            char[] chars = new char[barWidth];
            for (int i = 0; i < chars.Length; i++)
            {
                chars[i] = ' ';
            }
            chars[position] = '>';
            bar = new string(chars);
        }
        else
        {
            double clamped = Math.Max(0.0, Math.Min(1.0, fraction));
            int fill = (int)Math.Round(clamped * barWidth);
            bar = new string('#', fill) + new string('-', barWidth - fill);
        }
        string shownDetail = detail ?? "";
        if (shownDetail.Length > detailWidth)
        {
            if (detailWidth > 3)
            {
                int head = Math.Max(0, (detailWidth - 3) / 2);
                int tail = Math.Max(0, detailWidth - 3 - head);
                shownDetail = shownDetail.Substring(0, head) + "..." +
                    shownDetail.Substring(shownDetail.Length - tail);
            }
            else
            {
                shownDetail = shownDetail.Substring(0, Math.Max(0, detailWidth));
            }
        }
        string line = barLabel + " [" + bar + "] " + percentage +
            (shownDetail.Length > 0 ? " " + shownDetail : "");
        if (line.Length > width)
        {
            line = line.Substring(0, width);
        }
        if (line.Length < width)
        {
            line = line.PadRight(width);
        }
        Console.Write("\r" + line);
        Console.Out.Flush();
        barActive = true;
        lastBarWidth = line.Length;
    }

    public void CompleteProgress()
    {
        lock (sync)
        {
            if (barActive)
            {
                Console.WriteLine();
                barActive = false;
                lastBarWidth = 0;
            }
        }
    }

    public void DiscoveryStart(string phase)
    {
        lock (sync)
        {
            WriteLineLocked("Discovering entries (" + phase + ")...");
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
            WriteLineLocked(string.Format(CultureInfo.InvariantCulture,
                "Discovering entries ({0}): {1} dirs, {2} entries{3}",
                phase, directories, entries, suffix));
        }
    }

    public void DiscoveryComplete(string phase, long directories, int entries, TimeSpan elapsed)
    {
        lock (sync)
        {
            WriteLineLocked(string.Format(CultureInfo.InvariantCulture,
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
                WriteLineLocked(string.Format(CultureInfo.InvariantCulture,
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
            WriteLineLocked(string.Format(CultureInfo.InvariantCulture,
                "{0}: {1}/{2} ({3}%), {4} files{5}",
                state.Phase, state.CurrentEntry, state.TotalEntries, percent, files, entrySuffix));
        }
    }

    public void PhaseComplete(string phase, int entries, long files, TimeSpan elapsed)
    {
        lock (sync)
        {
            WriteLineLocked(string.Format(CultureInfo.InvariantCulture,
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
        var progress = new ProgressReporter();
        var ensuredDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var failedDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        if (MirrorMode)
        {
            if (StaleEntries.Count > 0)
            {
                progress.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting stale target entries ({0})...", StaleEntries.Count));
                foreach (StaleEntryOp entry in StaleEntries)
                {
                    string entryRelative = entry.RelativePath;
                    string entryFullPath = entry.FullPath;
                    long deletedItems = 0;
                    DateTime lastDeleteProgress = DateTime.UtcNow;
                    Action<string> deleteProgress = delegate(string currentPath)
                    {
                        deletedItems++;
                        DateTime deleteNow = DateTime.UtcNow;
                        if ((deleteNow - lastDeleteProgress).TotalSeconds < 0.25)
                        {
                            return;
                        }
                        lastDeleteProgress = deleteNow;
                        string displayPath = UsbMirrorCore.GetDisplayPath(TargetRoot, currentPath);
                        string lineMessage = string.Format(CultureInfo.InvariantCulture,
                            "Deleting stale target entry: {0} ({1} items) - path: {2}",
                            UsbMirrorCore.EscapePath(entryRelative), deletedItems, displayPath);
                        progress.ReportProgress(lineMessage, "Deleting stale entry", -1,
                            string.Format(CultureInfo.InvariantCulture,
                                "{0} items | {1}", deletedItems, displayPath), false);
                    };
                    progress.WriteLine("Removing stale target entry: " +
                        UsbMirrorCore.EscapePath(entryRelative));
                    try
                    {
                        RetroArchiveNative.DeleteDirectoryForce(entryFullPath, deleteProgress);
                        progress.WriteLine("Removed stale target entry: " +
                            UsbMirrorCore.EscapePath(entryRelative));
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        progress.Warning("Cannot remove stale target entry: " +
                            UsbMirrorCore.EscapePath(entryRelative) + ": " + ex.Message);
                    }
                }
            }

            if (EntryDeleteFiles.Count > 0 || EntryDeleteDirs.Count > 0)
            {
                progress.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting extra entry files/folders ({0} files, {1} folders)...",
                    EntryDeleteFiles.Count, EntryDeleteDirs.Count));
                int deletedFileIndex = 0;
                int deletedDirIndex = 0;
                int totalDeleteItems = EntryDeleteFiles.Count + EntryDeleteDirs.Count;
                DateTime lastEntryDeleteProgress = DateTime.UtcNow;
                Action<string> reportEntryDeleteProgress = delegate(string currentPath)
                {
                    DateTime entryDeleteNow = DateTime.UtcNow;
                    if ((entryDeleteNow - lastEntryDeleteProgress).TotalSeconds < 0.25)
                    {
                        return;
                    }
                    lastEntryDeleteProgress = entryDeleteNow;
                    string displayPath = UsbMirrorCore.GetDisplayPath(TargetRoot, currentPath);
                    string lineMessage = string.Format(CultureInfo.InvariantCulture,
                        "Deleting extra entry files/folders: {0}/{1} files, {2}/{3} folders - path: {4}",
                        deletedFileIndex, EntryDeleteFiles.Count, deletedDirIndex,
                        EntryDeleteDirs.Count, displayPath);
                    double fraction = totalDeleteItems > 0
                        ? (deletedFileIndex + deletedDirIndex) / (double)totalDeleteItems
                        : 0.0;
                    progress.ReportProgress(lineMessage, "Deleting extra files", fraction,
                        string.Format(CultureInfo.InvariantCulture,
                            "{0}/{1} files | {2}/{3} folders | {4}",
                            deletedFileIndex, EntryDeleteFiles.Count, deletedDirIndex,
                            EntryDeleteDirs.Count, displayPath), false);
                };
                foreach (DeleteFileOp file in EntryDeleteFiles)
                {
                    string fullPath = UsbMirrorCore.JoinPath(file.Root, file.RelativePath);
                    deletedFileIndex++;
                    try
                    {
                        RetroArchiveNative.DeleteFileForce(fullPath);
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        progress.Warning("Cannot remove file " +
                            UsbMirrorCore.EscapePath(fullPath) + ": " + ex.Message);
                    }
                    reportEntryDeleteProgress(fullPath);
                }
                foreach (DeleteDirOp dir in EntryDeleteDirs
                    .OrderByDescending(d => d.Depth)
                    .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
                {
                    string fullPath = UsbMirrorCore.JoinPath(dir.Root, dir.RelativePath);
                    deletedDirIndex++;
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
                        progress.Warning("Cannot remove empty folder " +
                            UsbMirrorCore.EscapePath(fullPath) + ": " + ex.Message);
                    }
                    reportEntryDeleteProgress(fullPath);
                }
            }

            int staleLooseCount = LooseDeleteFiles.Count + LooseDeleteDirs.Count;
            if (staleLooseCount > 0)
            {
                progress.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "Deleting stale loose files/folders ({0})...", staleLooseCount));
                foreach (DeleteFileOp file in LooseDeleteFiles)
                {
                    string fullPath = UsbMirrorCore.JoinPath(file.Root, file.RelativePath);
                    try
                    {
                        RetroArchiveNative.DeleteFileForce(fullPath);
                        progress.WriteLine("Removed stale loose file: " +
                            UsbMirrorCore.EscapePath(file.RelativePath));
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        progress.Warning("Cannot remove file " +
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
                            progress.WriteLine("Removed empty stale loose folder: " +
                                UsbMirrorCore.EscapePath(dir.RelativePath));
                        }
                        else
                        {
                            progress.Warning("Stale loose folder not empty, keeping: " +
                                UsbMirrorCore.EscapePath(dir.RelativePath));
                        }
                    }
                    catch (Exception ex)
                    {
                        result.DeleteFailures++;
                        progress.Warning("Cannot remove stale loose folder " +
                            UsbMirrorCore.EscapePath(dir.RelativePath) + ": " + ex.Message);
                    }
                }
            }
        }

        if (CopyFiles.Count > 0)
        {
            result.TotalCopyFiles = CopyFiles.Count;
            progress.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Copying files ({0} files, {1})...", CopyFiles.Count,
                UsbMirrorCore.FormatBytesValue(TotalCopyBytes)));
        }

        int copyIndex = 0;
        long completedBytes = 0;
        byte[] copyBuffer = new byte[1048576];
        Stopwatch copyRateClock = Stopwatch.StartNew();
        string lastEnsuredParent = null;
        DateTime lastCopyProgress = DateTime.UtcNow;
        foreach (CopyFileOp file in CopyFiles)
        {
            copyIndex++;
            string source = UsbMirrorCore.JoinPath(file.SourceRoot, file.RelativePath);
            string destination = UsbMirrorCore.JoinPath(file.DestinationRoot, file.RelativePath);
            string parent = UsbMirrorCore.GetParentPath(destination);
            if (!string.Equals(parent, lastEnsuredParent, StringComparison.OrdinalIgnoreCase))
            {
                bool parentOk = string.IsNullOrEmpty(parent) ||
                    EnsureDirectory(parent, ensuredDirs, failedDirs, result, progress);
                if (!parentOk)
                {
                    result.CopyFailures++;
                    continue;
                }
                lastEnsuredParent = parent;
            }
            long lastReportedFileBytes = 0;
            Action<long> copyProgress = null;
            if (file.Length >= 1048576L)
            {
                copyProgress = delegate(long bytesCopied)
                {
                    DateTime copyNow = DateTime.UtcNow;
                    if ((bytesCopied - lastReportedFileBytes) < 8L * 1024 * 1024 &&
                        (copyNow - lastCopyProgress).TotalSeconds < 0.25)
                    {
                        return;
                    }
                    lastReportedFileBytes = bytesCopied;
                    lastCopyProgress = copyNow;
                    int overallPercent = (int)Math.Floor((copyIndex * 100.0) / CopyFiles.Count);
                    if (overallPercent > 100)
                    {
                        overallPercent = 100;
                    }
                    int filePercent = file.Length > 0
                        ? (int)Math.Min(100L, (bytesCopied * 100L) / file.Length)
                        : 100;
                    long copiedTotal = completedBytes + bytesCopied;
                    double elapsed = Math.Max(0.001, copyRateClock.Elapsed.TotalSeconds);
                    string displayPath = UsbMirrorCore.GetDisplayPath(TargetRoot, destination);
                    string lineMessage = string.Format(CultureInfo.InvariantCulture,
                        "Copying files: {0}/{1} ({2}%), {3}, file {4}%: {5}",
                        copyIndex, CopyFiles.Count, overallPercent,
                        UsbMirrorCore.FormatBytesValue(copiedTotal),
                        filePercent, displayPath);
                    double fraction = TotalCopyBytes > 0
                        ? copiedTotal / (double)TotalCopyBytes
                        : copyIndex / (double)CopyFiles.Count;
                    progress.ReportProgress(lineMessage, "Copying files", fraction,
                        string.Format(CultureInfo.InvariantCulture,
                            "{0}/{1} | {2} | {3:F0} files/s | {4}/s | file {5}% | {6}",
                            copyIndex, CopyFiles.Count,
                            UsbMirrorCore.FormatBytesValue(copiedTotal),
                            copyIndex / elapsed,
                            UsbMirrorCore.FormatBytesValue((long)(copiedTotal / elapsed)),
                            filePercent, displayPath), false);
                };
            }
            string lastError = "";
            bool copied = false;
            for (int attempt = 1; attempt <= 3; attempt++)
            {
                try
                {
                    bool timestampOk;
                    if (copyProgress != null)
                    {
                        lastReportedFileBytes = 0;
                        timestampOk = RetroArchiveNative.CopyFileDataOnly(
                            source, destination, file.LastWriteTicksUtc, true, copyProgress, copyBuffer);
                    }
                    else
                    {
                        timestampOk = RetroArchiveNative.CopyFileDataOnly(
                            source, destination, file.LastWriteTicksUtc, true, null, copyBuffer);
                    }
                    if (!timestampOk)
                    {
                        result.TimestampWarnings++;
                    }
                    result.CopiedFiles++;
                    completedBytes += file.Length;
                    result.CopiedBytes = completedBytes;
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
                progress.Warning("Cannot copy " +
                    UsbMirrorCore.EscapePath(source) + " -> " +
                    UsbMirrorCore.EscapePath(destination) + " after 3 attempts: " + lastError);
            }
            if (copyIndex == CopyFiles.Count || (copyIndex & 15) == 0 || file.Length >= 1048576L)
            {
                DateTime now = DateTime.UtcNow;
                if ((now - lastCopyProgress) >= TimeSpan.FromSeconds(0.25) ||
                    copyIndex == CopyFiles.Count)
                {
                    lastCopyProgress = now;
                    int percent = (int)Math.Floor((copyIndex * 100.0) / CopyFiles.Count);
                    if (percent > 100)
                    {
                        percent = 100;
                    }
                    double elapsed = Math.Max(0.001, copyRateClock.Elapsed.TotalSeconds);
                    string displayPath = UsbMirrorCore.GetDisplayPath(TargetRoot, destination);
                    string lineMessage = string.Format(CultureInfo.InvariantCulture,
                        "Copying files: {0}/{1} ({2}%), {3}",
                        copyIndex, CopyFiles.Count, percent,
                        UsbMirrorCore.FormatBytesValue(completedBytes));
                    double fraction = TotalCopyBytes > 0
                        ? completedBytes / (double)TotalCopyBytes
                        : copyIndex / (double)CopyFiles.Count;
                    progress.ReportProgress(lineMessage, "Copying files", fraction,
                        string.Format(CultureInfo.InvariantCulture,
                            "{0}/{1} | {2} | {3:F0} files/s | {4}/s | {5}",
                            copyIndex, CopyFiles.Count,
                            UsbMirrorCore.FormatBytesValue(completedBytes),
                            copyIndex / elapsed,
                            UsbMirrorCore.FormatBytesValue((long)(completedBytes / elapsed)),
                            displayPath),
                        copyIndex == CopyFiles.Count);
                }
            }
        }
        int folderIndex = 0;
        DateTime lastFolderProgress = DateTime.UtcNow;
        foreach (CopyDirOp dir in CopyDirs
            .OrderBy(d => d.Depth)
            .ThenBy(d => d.RelativePath, StringComparer.OrdinalIgnoreCase))
        {
            folderIndex++;
            string destination = UsbMirrorCore.JoinPath(dir.DestinationRoot, dir.RelativePath);
            EnsureDirectory(destination, ensuredDirs, failedDirs, result, progress);
            DateTime now = DateTime.UtcNow;
            if ((now - lastFolderProgress).TotalSeconds >= 0.25 ||
                folderIndex == CopyDirs.Count)
            {
                lastFolderProgress = now;
                string displayPath = UsbMirrorCore.GetDisplayPath(TargetRoot, destination);
                string lineMessage = string.Format(CultureInfo.InvariantCulture,
                    "Creating folders: {0}/{1} - path: {2}",
                    folderIndex, CopyDirs.Count, displayPath);
                double fraction = CopyDirs.Count > 0
                    ? folderIndex / (double)CopyDirs.Count
                    : 1.0;
                progress.ReportProgress(lineMessage, "Creating folders", fraction,
                    string.Format(CultureInfo.InvariantCulture,
                        "{0}/{1} | {2}", folderIndex, CopyDirs.Count, displayPath),
                    folderIndex == CopyDirs.Count);
            }
        }
        progress.CompleteProgress();
        return result;
    }

    private static bool EnsureDirectory(
        string path,
        HashSet<string> ensuredDirs,
        HashSet<string> failedDirs,
        UsbMirrorApplyResult result,
        ProgressReporter progress)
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
            progress.Warning("Cannot create folder " +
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

    public static string GetDisplayPath(string rootPath, string fullPath)
    {
        string value = fullPath ?? "";
        if (value.StartsWith("\\\\?\\UNC\\"))
        {
            value = "\\\\" + value.Substring(8);
        }
        else if (value.StartsWith("\\\\?\\"))
        {
            value = value.Substring(4);
        }
        if (!string.IsNullOrEmpty(rootPath))
        {
            string root = rootPath.TrimEnd('\\', '/');
            string prefix = root + Path.DirectorySeparatorChar;
            if (value.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                value = value.Substring(prefix.Length);
            }
            else if (string.Equals(value, root, StringComparison.OrdinalIgnoreCase))
            {
                value = "";
            }
        }
        if (value.Length > 70)
        {
            value = "..." + value.Substring(value.Length - 67);
        }
        return value;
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

        reporter.ReportLine("Finalizing plan...", true);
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
                    targetScan, plan, copyRows, deleteRows, reporter, phaseName, index,
                    phaseEntries.Count);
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
        List<UsbMirrorEntryRow> deleteRows,
        ProgressReporter reporter,
        string phaseName,
        int entryIndex,
        int entryTotal)
    {
        string entryDestRoot = JoinPath(targetRoot, sourceEntry.RelativePath);
        int entryPercent = entryTotal > 0
            ? (int)Math.Floor((entryIndex * 100.0) / entryTotal)
            : 0;
        if (entryPercent > 100)
        {
            entryPercent = 100;
        }
        string entryDisplay = UsbMirrorCore.GetDisplayPath("", sourceEntry.RelativePath);
        reporter.ReportLine(string.Format(CultureInfo.InvariantCulture,
            "Comparing {0}: {1}/{2} ({3}%) - entry: {4} ({5} files, {6} dirs)",
            phaseName, entryIndex, entryTotal, entryPercent, entryDisplay,
            sourceScan.FileCount, sourceScan.Dirs.Count), true);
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
        int comparedFiles = 0;
        DateTime lastCompareProgress = DateTime.UtcNow;
        foreach (string key in sourceKeys)
        {
            comparedFiles++;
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
            if ((comparedFiles & 511) == 0 || comparedFiles == sourceKeys.Count)
            {
                DateTime now = DateTime.UtcNow;
                if ((now - lastCompareProgress).TotalSeconds >= 1.0)
                {
                    lastCompareProgress = now;
                    reporter.ReportLine(string.Format(CultureInfo.InvariantCulture,
                        "Comparing {0}: {1}/{2} ({3}%), {4}/{5} files - entry: {6}",
                        phaseName, entryIndex, entryTotal, entryPercent, comparedFiles,
                        sourceKeys.Count, entryDisplay), false);
                }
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
